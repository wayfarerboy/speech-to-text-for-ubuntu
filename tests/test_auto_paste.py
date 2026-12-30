"""Tests for Auto-Paste into an armed Target Window (#16)."""

import os
import re
import subprocess
from unittest import mock

import pytest

from auto_paste import (
    ActivationResult,
    AutoPaste,
    FocusState,
    KWinError,
    KWinFocusSwapper,
    build_activate_script,
    build_capture_script,
    build_restore_script,
    build_window_exists_script,
)
from transcript_delivery import TranscriptDelivery
from tests.fake_adapters import FakeTyper


class _RecordingTyper(FakeTyper):
    def __init__(self, events):
        super().__init__()
        self._events = events

    def copy_to_clipboard(self, text):
        self._events.append(("clipboard", text))
        return super().copy_to_clipboard(text)


class FakeKWin:
    def __init__(
        self,
        events=None,
        result=None,
        activate_error=None,
        restore_error=None,
        window_exists=None,
        exists_error=None,
    ):
        self.events = events if events is not None else []
        self.result = result or ActivationResult(
            activated=True,
            previous=FocusState("prev-window", "prev-desktop"),
        )
        self.activate_error = activate_error
        self.restore_error = restore_error
        self._window_exists = window_exists
        self.exists_error = exists_error
        self.activated = []
        self.restored = []
        self.exists_checked = []

    def activate(self, target_window_id):
        self.events.append(("activate", target_window_id))
        self.activated.append(target_window_id)
        if self.activate_error is not None:
            raise self.activate_error
        return self.result

    def restore(self, state):
        self.events.append(("restore", state.window_id, state.desktop_id))
        self.restored.append(state)
        if self.restore_error is not None:
            raise self.restore_error

    def window_exists(self, window_id):
        self.exists_checked.append(window_id)
        if self.exists_error is not None:
            raise self.exists_error
        if isinstance(self._window_exists, list):
            if self._window_exists:
                return self._window_exists.pop(0)
            return True
        if callable(self._window_exists):
            return bool(self._window_exists(window_id))
        if self._window_exists is None:
            return True
        return bool(self._window_exists)


class FakeXdotoolRunner:
    def __init__(
        self,
        events=None,
        fail_on=None,
        returncode_for=None,
    ):
        self.events = events if events is not None else []
        self.calls = []
        self.fail_on = fail_on
        self.returncode_for = returncode_for

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[1] == "type":
            self.events.append(("xdotool-type", cmd))
        else:
            self.events.append(("xdotool-key", cmd))
        if self.fail_on is not None and self.fail_on(cmd):
            raise subprocess.CalledProcessError(1, cmd, stderr="boom")
        if self.returncode_for is not None:
            rc = self.returncode_for(cmd)
            if rc is not None:
                return mock.Mock(returncode=rc, stdout="", stderr="")
        return mock.Mock(returncode=0, stdout="", stderr="")


class TestArmedDeliveryOrdering:
    def test_clipboard_activate_type_return_restore_order(self):
        events = []
        typer = _RecordingTyper(events)
        kwin = FakeKWin(events=events)
        runner = FakeXdotoolRunner(events=events)
        auto_paste = AutoPaste(kwin=kwin, runner=runner)
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")

        assert events == [
            ("clipboard", "hello world"),
            ("activate", "target-uuid"),
            (
                "xdotool-type",
                ["xdotool", "type", "--delay", "5", "hello world"],
            ),
            ("xdotool-key", ["xdotool", "key", "Return"]),
            ("restore", "prev-window", "prev-desktop"),
        ]

    def test_types_plain_text_without_trailing_space(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner()
        auto_paste = AutoPaste(kwin=kwin, runner=runner)
        delivery = TranscriptDelivery(
            FakeTyper(),
            target_window_provider=lambda: "target-uuid",
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")

        type_call = runner.calls[0]
        assert type_call[-1] == "hello world"
        assert not type_call[-1].endswith(" ")
        assert runner.calls[1] == ["xdotool", "key", "Return"]

    def test_never_clicks_scrolls_or_sends_other_keys(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner()
        delivery = TranscriptDelivery(
            FakeTyper(),
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=kwin, runner=runner),
        )

        delivery.deliver("hello world")

        assert len(runner.calls) == 2
        assert runner.calls[0][:2] == ["xdotool", "type"]
        assert runner.calls[1] == ["xdotool", "key", "Return"]
        for cmd in runner.calls:
            joined = " ".join(cmd)
            assert "click" not in joined
            assert "scroll" not in joined
            assert "keyup" not in joined

    def test_transcript_remains_in_clipboard_after_delivery(self):
        typer = FakeTyper()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=FakeKWin(), runner=FakeXdotoolRunner()),
        )

        delivery.deliver("hello world")

        assert typer.copied == ["hello world"]


class TestNoReturnOnFailure:
    def test_type_exception_skips_return_and_restores_focus(self):
        events = []
        kwin = FakeKWin(events=events)
        runner = FakeXdotoolRunner(
            events=events, fail_on=lambda cmd: cmd[1] == "type",
        )
        typer = _RecordingTyper(events)
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=kwin, runner=runner),
        )

        delivery.deliver("hello world")  # must not raise

        assert not any(cmd[:2] == ["xdotool", "key"] for cmd in runner.calls)
        assert events[-1] == ("restore", "prev-window", "prev-desktop")
        assert typer.copied == ["hello world"]

    def test_type_nonzero_exit_skips_return_and_restores_focus(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner(
            returncode_for=lambda cmd: 7 if cmd[1] == "type" else None,
        )
        delivery = TranscriptDelivery(
            FakeTyper(),
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=kwin, runner=runner),
        )

        delivery.deliver("hello world")

        assert not any(cmd[:2] == ["xdotool", "key"] for cmd in runner.calls)
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]

    def test_empty_text_is_noop_even_when_armed(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner()
        typer = FakeTyper()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=kwin, runner=runner),
        )

        delivery.deliver("")
        delivery.deliver("   ")
        delivery.deliver(None)

        assert typer.copied == []
        assert runner.calls == []
        assert kwin.activated == []

    def test_auto_paste_empty_text_does_not_send_return(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner()
        auto_paste = AutoPaste(kwin=kwin, runner=runner)

        assert auto_paste.deliver("   ", "target-uuid") is False

        assert runner.calls == []
        assert kwin.activated == []

    def test_return_failure_never_raises_and_restores_focus(self):
        kwin = FakeKWin()
        runner = FakeXdotoolRunner(
            fail_on=lambda cmd: cmd[1] == "key",
        )
        delivery = TranscriptDelivery(
            FakeTyper(),
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=kwin, runner=runner),
        )

        delivery.deliver("hello world")  # must not raise

        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]


class TestStaleTargetWindow:
    def test_stale_target_clears_binding_and_is_clipboard_only(self):
        events = []
        kwin = FakeKWin(
            events=events,
            result=ActivationResult(
                activated=False,
                target_gone=True,
                previous=FocusState("prev-window", "prev-desktop"),
            ),
        )
        runner = FakeXdotoolRunner(events=events)
        typer = _RecordingTyper(events)
        clear = mock.Mock()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "closed-window-uuid",
            auto_paste=AutoPaste(
                kwin=kwin,
                runner=runner,
                clear_target_window=clear,
            ),
        )

        delivery.deliver("hello world")

        clear.assert_called_once_with()
        assert typer.copied == ["hello world"]
        assert runner.calls == []
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]

    def test_stale_target_without_previous_state_still_clears(self):
        kwin = FakeKWin(
            result=ActivationResult(
                activated=False,
                target_gone=True,
                previous=FocusState("", ""),
            ),
        )
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=FakeXdotoolRunner(),
            clear_target_window=clear,
        )

        assert auto_paste.deliver("hello world", "gone") is False

        clear.assert_called_once_with()


class TestDisarmedAndFailurePaths:
    def test_disarmed_types_focused_window_and_never_autopastes(self):
        typer = FakeTyper()
        auto_paste = mock.Mock()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: None,
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")

        assert typer.texts == ["hello world"]
        auto_paste.deliver.assert_not_called()

    def test_provider_failure_falls_back_to_clipboard_only(self):
        typer = FakeTyper()
        auto_paste = mock.Mock()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=mock.Mock(
                side_effect=RuntimeError("state unreadable")
            ),
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")  # must not raise

        assert typer.copied == ["hello world"]
        auto_paste.deliver.assert_not_called()

    def test_auto_paste_exception_never_propagates(self):
        typer = FakeTyper()
        auto_paste = mock.Mock()
        auto_paste.deliver.side_effect = RuntimeError("boom")
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")  # must not raise

        assert typer.copied == ["hello world"]
        auto_paste.deliver.assert_called_once_with("hello world", "target-uuid")

    def test_activation_failure_restores_focus_and_skips_typing(self):
        kwin = FakeKWin(
            result=ActivationResult(
                activated=False,
                target_gone=False,
                previous=FocusState("prev-window", "prev-desktop"),
            ),
        )
        runner = FakeXdotoolRunner()
        auto_paste = AutoPaste(kwin=kwin, runner=runner)

        assert auto_paste.deliver("hello world", "target-uuid") is False

        assert runner.calls == []
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]

    def test_activation_exception_never_raises(self):
        kwin = FakeKWin(activate_error=RuntimeError("KWin gone"))
        runner = FakeXdotoolRunner()
        auto_paste = AutoPaste(kwin=kwin, runner=runner)

        assert auto_paste.deliver("hello world", "target-uuid") is False
        assert runner.calls == []

    def test_restore_failure_never_raises(self):
        kwin = FakeKWin(restore_error=RuntimeError("restore failed"))
        runner = FakeXdotoolRunner()
        auto_paste = AutoPaste(kwin=kwin, runner=runner)

        assert auto_paste.deliver("hello world", "target-uuid") is True


class TestTargetLossMidDelivery:
    def test_target_gone_before_typing_clears_binding_restores_and_skips_injection(
        self, caplog,
    ):
        kwin = FakeKWin(window_exists=False)
        runner = FakeXdotoolRunner()
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        clear.assert_called_once_with()
        assert runner.calls == []
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Target gone" in logs
        assert "Injection failed" not in logs

    def test_target_gone_after_typing_clears_binding_restores_and_skips_return(
        self, caplog,
    ):
        kwin = FakeKWin(window_exists=[True, False])
        runner = FakeXdotoolRunner()
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        assert [cmd[1] for cmd in runner.calls] == ["type"]
        clear.assert_called_once_with()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Target gone" in logs
        assert "after typing" in logs

    def test_target_gone_mid_delivery_keeps_full_transcript_in_clipboard(self):
        events = []
        typer = _RecordingTyper(events)
        kwin = FakeKWin(events=events, window_exists=[True, False])
        runner = FakeXdotoolRunner(events=events)
        clear = mock.Mock()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(
                kwin=kwin,
                runner=runner,
                clear_target_window=clear,
            ),
        )

        delivery.deliver("hello world")

        assert typer.copied == ["hello world"]
        assert not any(cmd[:2] == ["xdotool", "key"] for cmd in runner.calls)
        clear.assert_called_once_with()
        assert events[-1] == ("restore", "prev-window", "prev-desktop")

    def test_liveness_check_error_aborts_as_focus_swap_failure(self, caplog):
        kwin = FakeKWin(exists_error=KWinError("qdbus timed out"))
        runner = FakeXdotoolRunner()
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        assert runner.calls == []
        clear.assert_not_called()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Focus swap failed" in logs
        assert "Target gone" not in logs

    def test_return_failure_with_live_target_logs_injection_not_target_gone(
        self, caplog,
    ):
        kwin = FakeKWin(window_exists=True)
        runner = FakeXdotoolRunner(fail_on=lambda cmd: cmd[1] == "key")
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        clear.assert_not_called()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Injection failed" in logs
        assert "Target gone" not in logs

    def test_return_failure_with_gone_target_clears_and_logs_target_gone(
        self, caplog,
    ):
        kwin = FakeKWin(window_exists=[True, True, False])
        runner = FakeXdotoolRunner(fail_on=lambda cmd: cmd[1] == "key")
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        clear.assert_called_once_with()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Target gone" in logs
        assert "Injection failed" not in logs

    def test_activation_failure_logs_focus_swap_not_target_gone(self, caplog):
        kwin = FakeKWin(
            result=ActivationResult(
                activated=False,
                target_gone=False,
                previous=FocusState("prev-window", "prev-desktop"),
            ),
        )
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=FakeXdotoolRunner(),
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        clear.assert_not_called()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Focus swap failed" in logs
        assert "Target gone" not in logs

    def test_typing_failure_logs_injection_not_target_gone(self, caplog):
        kwin = FakeKWin(window_exists=True)
        runner = FakeXdotoolRunner(fail_on=lambda cmd: cmd[1] == "type")
        clear = mock.Mock()
        auto_paste = AutoPaste(
            kwin=kwin,
            runner=runner,
            clear_target_window=clear,
        )

        with caplog.at_level("WARNING"):
            assert auto_paste.deliver("hello world", "target-uuid") is False

        clear.assert_not_called()
        assert kwin.restored == [FocusState("prev-window", "prev-desktop")]
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert "Injection failed" in logs
        assert "Target gone" not in logs


class TestKWinScripts:
    def test_capture_script_captures_active_window_and_desktop(self):
        script = build_capture_script("RESULT", "nonce-1")

        assert "workspace.activeWindow" in script
        assert "workspace.currentDesktop" in script
        assert '"|captured|"' in script
        assert "print(" in script
        assert "print(RESULT_KEY" in script
        assert "writeConfig" not in script
        assert "workspace.stackingOrder" in script

    def test_activate_script_handles_minimized_and_other_desktop(self):
        script = build_activate_script("target-uuid", "RESULT", "nonce-1")

        assert '"target-uuid"' in script
        assert '"nonce-1"' in script
        assert "target.minimized = false" in script
        assert "workspace.currentDesktop = wanted" in script
        assert "workspace.activeWindow = target" in script
        assert "onAllDesktops" in script
        assert '"target_gone"' in script
        assert '"activated"' in script
        assert "print(" in script
        assert "writeConfig" not in script
        assert "workspace.stackingOrder" in script

    def test_restore_script_restores_window_and_desktop(self):
        script = build_restore_script("prev-window", "prev-desktop")

        assert '"prev-window"' in script
        assert '"prev-desktop"' in script
        assert "workspace.activeWindow = prev" in script
        assert "workspace.currentDesktop = desktop" in script

    def test_window_exists_script_uses_stacking_order(self):
        script = build_window_exists_script("target-uuid", "RESULT", "nonce-2")

        assert '"target-uuid"' in script
        assert '"nonce-2"' in script
        assert "findWindow(WINDOW_ID)" in script
        assert '"exists"' in script
        assert '"gone"' in script
        assert "print(" in script
        assert "workspace.stackingOrder" in script
        assert "writeConfig" not in script


class TestKWinFocusSwapper:
    def test_activate_and_restore_through_fake_qdbus(self):
        class FakeQdbusRunner:
            def __init__(self):
                self.calls = []
                self.nonce = None
                self.loaded_scripts = []
                self.journal = []

            def __call__(self, cmd, **kwargs):
                self.calls.append(cmd)
                if any("loadScript" in part for part in cmd):
                    script_path = cmd[-1]
                    with open(script_path) as f:
                        source = f.read()
                    self.loaded_scripts.append(source)
                    match = re.search(
                        r'var NONCE = "([0-9a-f]+)";', source,
                    )
                    if match:
                        self.nonce = match.group(1)
                    return mock.Mock(
                        returncode=0, stdout="7\n", stderr="",
                    )
                if (
                    len(cmd) > 2
                    and cmd[-1] == "org.kde.kwin.Script.run"
                    and self.nonce is not None
                ):
                    self.journal.append(
                        "js: STTAutoPasteResult|"
                        + self.nonce
                        + "|activated|prev-uuid|desk-2"
                    )
                return mock.Mock(returncode=0, stdout="", stderr="")

        runner = FakeQdbusRunner()
        swapper = KWinFocusSwapper(
            runner=runner,
            journal_reader=lambda since: runner.journal,
            result_timeout=0.2,
            poll_interval=0.001,
        )

        result = swapper.activate("target-uuid")

        assert result.activated is True
        assert result.target_gone is False
        assert result.previous == FocusState("prev-uuid", "desk-2")
        assert any(
            any("loadScript" in part for part in cmd)
            for cmd in runner.calls
        )
        assert any(
            "org.kde.kwin.Script.run" in cmd for cmd in runner.calls
        )

        swapper.restore(result.previous)
        restore_source = runner.loaded_scripts[-1]
        assert '"prev-uuid"' in restore_source
        assert '"desk-2"' in restore_source

    def test_activate_gone_target_reports_target_gone(self):
        class FakeQdbusRunner:
            def __init__(self):
                self.journal = []

            def __call__(self, cmd, **kwargs):
                if any("loadScript" in part for part in cmd):
                    with open(cmd[-1]) as f:
                        source = f.read()
                    match = re.search(
                        r'var NONCE = "([0-9a-f]+)";', source,
                    )
                    self.nonce = match.group(1)
                    return mock.Mock(
                        returncode=0, stdout="3\n", stderr="",
                    )
                if (
                    len(cmd) > 2
                    and cmd[-1] == "org.kde.kwin.Script.run"
                    and getattr(self, "nonce", None) is not None
                ):
                    self.journal.append(
                        "js: STTAutoPasteResult|"
                        + self.nonce
                        + "|target_gone|prev-uuid|desk-1"
                    )
                return mock.Mock(returncode=0, stdout="", stderr="")

        runner = FakeQdbusRunner()
        swapper = KWinFocusSwapper(
            runner=runner,
            journal_reader=lambda since: runner.journal,
            result_timeout=0.2,
            poll_interval=0.001,
        )

        result = swapper.activate("gone-uuid")

        assert result.activated is False
        assert result.target_gone is True
        assert result.previous == FocusState("prev-uuid", "desk-1")


class TestDesktopEnvironmentThreading:
    """The desktop-session environment and user credentials reach every
    Auto-Paste subprocess (qdbus6 and xdotool)."""

    def test_desktop_env_reaches_qdbus6_journalctl_and_xdotool(
        self, tmp_path, monkeypatch,
    ):
        env = {
            "HOME": str(tmp_path),
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": "/home/desktop/.Xauthority",
        }
        calls = []

        class RecordingRunner:
            def __init__(self):
                self.nonce = None
                self.is_exists_query = False
                self.journal = []

            def __call__(self, cmd, **kwargs):
                calls.append((cmd, kwargs))
                if cmd[0] == "journalctl":
                    return mock.Mock(
                        returncode=0,
                        stdout="\n".join(self.journal),
                        stderr="",
                    )
                if cmd[0] == "qdbus6":
                    if any("loadScript" in part for part in cmd):
                        with open(cmd[-1]) as f:
                            source = f.read()
                        match = re.search(
                            r'var NONCE = "([0-9a-f]+)";', source,
                        )
                        if match:
                            self.nonce = match.group(1)
                        self.is_exists_query = "var WINDOW_ID =" in source
                        return mock.Mock(
                            returncode=0, stdout="7\n", stderr="",
                        )
                    if (
                        len(cmd) > 2
                        and cmd[-1] == "org.kde.kwin.Script.run"
                        and self.nonce is not None
                    ):
                        # Answer the target-liveness query distinctly from
                        # the activation script so mid-delivery liveness
                        # checks see a live Target Window.
                        if self.is_exists_query:
                            self.journal.append(
                                "js: STTAutoPasteResult|"
                                + self.nonce + "|exists"
                            )
                        else:
                            self.journal.append(
                                "js: STTAutoPasteResult|"
                                + self.nonce
                                + "|activated|prev-uuid|desk-2"
                            )
                return mock.Mock(returncode=0, stdout="", stderr="")

        # Simulate the Key Listener running as root for the desktop user.
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        runner = RecordingRunner()
        swapper = KWinFocusSwapper(
            runner=runner,
            result_timeout=0.2,
            poll_interval=0.001,
            env=env,
            user_uid=1000,
            user_gid=1000,
        )
        auto_paste = AutoPaste(
            kwin=swapper,
            runner=runner,
            env=env,
            user_uid=1000,
            user_gid=1000,
        )

        assert auto_paste.deliver("hello", "target-uuid") is True

        qdbus_calls = [kw for cmd, kw in calls if cmd[0] == "qdbus6"]
        journal_calls = [kw for cmd, kw in calls if cmd[0] == "journalctl"]
        xdotool_calls = [kw for cmd, kw in calls if cmd[0] == "xdotool"]
        assert qdbus_calls, "expected qdbus6 invocations"
        assert journal_calls, "expected journalctl invocations"
        assert len(xdotool_calls) == 2, "expected type + Return xdotool calls"
        for kwargs in qdbus_calls + journal_calls + xdotool_calls:
            assert kwargs["env"] == env
            assert callable(kwargs.get("preexec_fn"))

    def test_no_demotion_when_already_desktop_user(self, monkeypatch):
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        env = {"DISPLAY": ":0"}
        calls = []

        def runner(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(returncode=0, stdout="", stderr="")

        auto_paste = AutoPaste(
            kwin=FakeKWin(),
            runner=runner,
            env=env,
            user_uid=1000,
            user_gid=1000,
        )
        assert auto_paste.deliver("hello", "target-uuid") is True

        assert calls
        for _, kwargs in calls:
            assert kwargs["env"] == env
            assert "preexec_fn" not in kwargs

    def test_default_auto_paste_inherits_environment_without_demotion(
        self, monkeypatch,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        calls = []

        def runner(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(returncode=0, stdout="", stderr="")

        auto_paste = AutoPaste(kwin=FakeKWin(), runner=runner)
        assert auto_paste.deliver("hello", "target-uuid") is True

        for _, kwargs in calls:
            assert kwargs["env"] is os.environ
            assert "preexec_fn" not in kwargs

    def test_transcript_delivery_threads_env_and_credentials_to_auto_paste(self):
        env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        typer = FakeTyper()
        with mock.patch("transcript_delivery.AutoPaste") as mock_auto_paste:
            delivery = TranscriptDelivery(
                typer,
                target_window_provider=lambda: "win-1",
                env=env,
                user_uid=1000,
                user_gid=1000,
            )
        mock_auto_paste.assert_called_once()
        kwargs = mock_auto_paste.call_args.kwargs
        assert kwargs["env"] == env
        assert kwargs["user_uid"] == 1000
        assert kwargs["user_gid"] == 1000
        # Keep the delivery object alive long enough to satisfy the patch.
        assert delivery is not None


class TestKWinFocusSwapperLiveness:
    def _swapper_for_status(self, status):
        class FakeQdbusRunner:
            def __init__(self):
                self.nonce = None
                self.journal = []

            def __call__(self, cmd, **kwargs):
                if any("loadScript" in part for part in cmd):
                    with open(cmd[-1]) as f:
                        source = f.read()
                    match = re.search(
                        r'var NONCE = "([0-9a-f]+)";', source,
                    )
                    if match:
                        self.nonce = match.group(1)
                    return mock.Mock(returncode=0, stdout="5\n", stderr="")
                if (
                    len(cmd) > 2
                    and cmd[-1] == "org.kde.kwin.Script.run"
                    and self.nonce is not None
                ):
                    self.journal.append(
                        "js: STTAutoPasteResult|"
                        + self.nonce
                        + "|"
                        + status
                    )
                return mock.Mock(returncode=0, stdout="", stderr="")

        runner = FakeQdbusRunner()
        return KWinFocusSwapper(
            runner=runner,
            journal_reader=lambda since: runner.journal,
            result_timeout=0.2,
            poll_interval=0.001,
        )

    def test_window_exists_true_for_live_target(self):
        swapper = self._swapper_for_status("exists")
        assert swapper.window_exists("target-uuid") is True

    def test_window_exists_false_for_gone_target(self):
        swapper = self._swapper_for_status("gone")
        assert swapper.window_exists("gone-uuid") is False

    def test_window_exists_rejects_unexpected_status(self):
        swapper = self._swapper_for_status("bogus")
        with pytest.raises(KWinError):
            swapper.window_exists("target-uuid")


class _FailureQdbusRunner:
    """Fake qdbus runner serving capture + configurable activation results."""

    def __init__(self, activation_suffix):
        # None means the activation result never appears (timeout).
        self.activation_suffix = activation_suffix
        self.calls = []
        self.loaded_scripts = []
        self.journal = []
        self._scripts = {}
        self._current = None

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if any("loadScript" in part for part in cmd):
            script_path = cmd[-1]
            with open(script_path) as f:
                source = f.read()
            self.loaded_scripts.append(source)
            match = re.search(r'var NONCE = "([0-9a-f]+)";', source)
            nonce = match.group(1) if match else None
            script_id = len(self._scripts) + 1
            self._scripts[script_id] = (source, nonce)
            self._current = script_id
            return mock.Mock(
                returncode=0, stdout="%s\n" % script_id, stderr="",
            )
        if any("Script.run" in part for part in cmd):
            source, nonce = self._scripts.get(self._current, ("", None))
            if nonce:
                if "var TARGET_ID =" in source:
                    if self.activation_suffix is not None:
                        self.journal.append(
                            "js: STTAutoPasteResult|"
                            + nonce + "|" + self.activation_suffix
                        )
                elif "|captured|" in source:
                    self.journal.append(
                        "js: STTAutoPasteResult|"
                        + nonce + "|captured|prev-uuid|desk-2"
                    )
                elif "var WINDOW_ID =" in source:
                    # Mid-delivery liveness checks see a live Target
                    # Window; the post-activation failure cases abort
                    # before reaching this query.
                    self.journal.append(
                        "js: STTAutoPasteResult|" + nonce + "|exists"
                    )
        return mock.Mock(returncode=0, stdout="", stderr="")


_POST_ACTIVATION_FAILURES = [
    (None, "Timed out waiting for KWin activation result"),
    ("broken", "Malformed KWin activation result"),
    (
        "exploded|prev-uuid|desk-2",
        "unexpected activation status",
    ),
]


class TestPostActivationFailureRestoresFocus:
    @pytest.mark.parametrize(
        "activation_suffix, expected_error",
        _POST_ACTIVATION_FAILURES,
        ids=["timeout", "malformed-result", "unexpected-status"],
    )
    def test_swapper_keeps_captured_focus_when_activation_fails(
        self, activation_suffix, expected_error,
    ):
        runner = _FailureQdbusRunner(activation_suffix)
        swapper = KWinFocusSwapper(
            runner=runner,
            journal_reader=lambda since: runner.journal,
            result_timeout=0.05,
            poll_interval=0.001,
        )

        with pytest.raises(KWinError, match=expected_error):
            swapper.activate("target-uuid")

        assert swapper.previous_focus == FocusState("prev-uuid", "desk-2")

    @pytest.mark.parametrize(
        "activation_suffix",
        [suffix for suffix, _error in _POST_ACTIVATION_FAILURES],
        ids=["timeout", "malformed-result", "unexpected-status"],
    )
    def test_delivery_restores_focus_and_never_sends_return(
        self, activation_suffix,
    ):
        qdbus = _FailureQdbusRunner(activation_suffix)
        swapper = KWinFocusSwapper(
            runner=qdbus,
            journal_reader=lambda since: qdbus.journal,
            result_timeout=0.05,
            poll_interval=0.001,
        )
        events = []
        typer = _RecordingTyper(events)
        xdotool = FakeXdotoolRunner(events=events)
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=swapper, runner=xdotool),
        )

        delivery.deliver("hello world")  # must not raise

        # Activation script ran (focus may already have moved).
        assert any("var TARGET_ID =" in s for s in qdbus.loaded_scripts)
        # No typing and therefore no Return was sent.
        assert xdotool.calls == []
        assert not any(
            cmd[:2] == ["xdotool", "key"] for cmd in xdotool.calls
        )
        # Restore ran for the independently captured previous focus.
        restore_scripts = [
            s for s in qdbus.loaded_scripts if "var PREV_WINDOW =" in s
        ]
        assert restore_scripts
        assert '"prev-uuid"' in restore_scripts[-1]
        assert '"desk-2"' in restore_scripts[-1]
        # Transcript remains in the clipboard.
        assert typer.copied == ["hello world"]

    def test_normal_delivery_uses_independently_captured_focus(self):
        qdbus = _FailureQdbusRunner("activated||")
        swapper = KWinFocusSwapper(
            runner=qdbus,
            journal_reader=lambda since: qdbus.journal,
            result_timeout=0.05,
            poll_interval=0.001,
        )
        xdotool = FakeXdotoolRunner()
        typer = FakeTyper()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "target-uuid",
            auto_paste=AutoPaste(kwin=swapper, runner=xdotool),
        )

        delivery.deliver("hello world")

        assert [cmd[1] for cmd in xdotool.calls] == ["type", "key"]
        assert typer.copied == ["hello world"]
        restore_scripts = [
            s for s in qdbus.loaded_scripts if "var PREV_WINDOW =" in s
        ]
        assert restore_scripts
        assert '"prev-uuid"' in restore_scripts[-1]
        assert '"desk-2"' in restore_scripts[-1]
