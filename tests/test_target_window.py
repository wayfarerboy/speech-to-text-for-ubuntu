"""Tests for target_window.py — arm/disarm toggle (#15)."""

import json
import os
from unittest import mock

import pytest

import config
import target_window as tw


@pytest.fixture
def state_file(tmp_path):
    return str(tmp_path / "target_window_state.json")


class TestDefaultStateFileConfig:
    def test_default_state_file_matches_config(self):
        assert tw.DEFAULT_STATE_FILE == config.TARGET_WINDOW_STATE_FILE


class TestLoadTargetWindow:
    def test_returns_none_when_no_file(self, state_file):
        assert tw.load_target_window(state_file) is None

    def test_returns_none_on_corrupt_file(self, state_file):
        with open(state_file, "w") as f:
            f.write("not json")
        assert tw.load_target_window(state_file) is None

    def test_returns_saved_window_id(self, state_file):
        tw.save_target_window("win-123", state_file)
        assert tw.load_target_window(state_file) == "win-123"


class TestSaveAndClear:
    def test_save_persists_across_loads(self, state_file):
        tw.save_target_window("win-abc", state_file)
        assert tw.load_target_window(state_file) == "win-abc"
        # Simulate a fresh process reading the same state file (service
        # restart) — persistence just means reading the same path again.
        assert tw.load_target_window(state_file) == "win-abc"

    def test_clear_removes_binding(self, state_file):
        tw.save_target_window("win-abc", state_file)
        tw.clear_target_window(state_file)
        assert tw.load_target_window(state_file) is None

    def test_clear_is_noop_when_nothing_armed(self, state_file):
        tw.clear_target_window(state_file)  # must not raise


class TestPickWindowViaKwin:
    def test_returns_uuid_on_success(self):
        result = mock.Mock(returncode=0, stdout="uuid: abc-123-def\n", stderr="")
        runner = mock.Mock(return_value=result)
        assert tw.pick_window_via_kwin(runner=runner) == "abc-123-def"

    def test_returns_none_on_cancel(self):
        result = mock.Mock(
            returncode=0,
            stdout="uuid: 00000000-0000-0000-0000-000000000000\n",
            stderr="",
        )
        runner = mock.Mock(return_value=result)
        assert tw.pick_window_via_kwin(runner=runner) is None

    def test_returns_none_on_nonzero_exit(self):
        result = mock.Mock(returncode=1, stdout="", stderr="boom")
        runner = mock.Mock(return_value=result)
        assert tw.pick_window_via_kwin(runner=runner) is None

    def test_returns_none_on_runner_exception(self):
        runner = mock.Mock(side_effect=RuntimeError("qdbus6 not found"))
        assert tw.pick_window_via_kwin(runner=runner) is None

    def test_returns_none_on_missing_uuid_line(self):
        result = mock.Mock(returncode=0, stdout="nothing useful\n", stderr="")
        runner = mock.Mock(return_value=result)
        assert tw.pick_window_via_kwin(runner=runner) is None


class TestToggleTargetWindow:
    def test_disarmed_and_picker_chooses_window_arms_it(self, state_file):
        picker = mock.Mock(return_value="win-xyz")

        result = tw.toggle_target_window(state_file=state_file, picker=picker)

        assert result == "win-xyz"
        assert tw.load_target_window(state_file) == "win-xyz"
        picker.assert_called_once()

    def test_disarmed_and_picker_cancelled_stays_disarmed(self, state_file):
        picker = mock.Mock(return_value=None)

        result = tw.toggle_target_window(state_file=state_file, picker=picker)

        assert result is None
        assert tw.load_target_window(state_file) is None

    def test_armed_toggles_back_to_disarmed(self, state_file):
        tw.save_target_window("win-already-armed", state_file)
        picker = mock.Mock(return_value="should-not-be-called")

        result = tw.toggle_target_window(state_file=state_file, picker=picker)

        assert result is None
        assert tw.load_target_window(state_file) is None
        picker.assert_not_called()

    def test_toggle_twice_arms_then_disarms(self, state_file):
        picker = mock.Mock(return_value="win-1")

        first = tw.toggle_target_window(state_file=state_file, picker=picker)
        second = tw.toggle_target_window(state_file=state_file, picker=picker)

        assert first == "win-1"
        assert second is None
        assert tw.load_target_window(state_file) is None


class TestPickerDesktopEnvironmentThreading:
    """Root-run Key Listener reaches KWin through the desktop env/user."""

    ENV = {
        "HOME": "/home/desktop",
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-0",
        "XDG_RUNTIME_DIR": "/run/user/1000",
        "XAUTHORITY": "/home/desktop/.Xauthority",
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
    }

    def test_root_run_picker_receives_env_and_demotes(self, monkeypatch):
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        calls = []

        def runner(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(
                returncode=0, stdout="uuid: win-1\n", stderr="",
            )

        result = tw.pick_window_via_kwin(
            runner=runner,
            env=self.ENV,
            user_uid=1000,
            user_gid=1000,
        )

        assert result == "win-1"
        assert len(calls) == 1
        cmd, kwargs = calls[0]
        assert cmd[:4] == [
            "qdbus6", "org.kde.KWin", "/KWin",
            "org.kde.KWin.queryWindowInfo",
        ]
        assert kwargs["env"] == self.ENV
        assert callable(kwargs["preexec_fn"])

        setgid = mock.Mock()
        setuid = mock.Mock()
        monkeypatch.setattr(os, "setgid", setgid)
        monkeypatch.setattr(os, "setuid", setuid)
        kwargs["preexec_fn"]()
        setgid.assert_called_once_with(1000)
        setuid.assert_called_once_with(1000)

    def test_user_service_picker_does_not_demote(self, monkeypatch):
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        calls = []

        def runner(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(returncode=0, stdout="uuid: win-1\n", stderr="")

        assert tw.pick_window_via_kwin(
            runner=runner,
            env=self.ENV,
            user_uid=1000,
            user_gid=1000,
        ) == "win-1"

        _, kwargs = calls[0]
        assert kwargs["env"] == self.ENV
        assert "preexec_fn" not in kwargs

    def test_default_picker_inherits_environment_without_demotion(
        self, monkeypatch,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        calls = []

        def runner(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(returncode=0, stdout="uuid: win-1\n", stderr="")

        assert tw.pick_window_via_kwin(runner=runner) == "win-1"

        _, kwargs = calls[0]
        assert kwargs["env"] is os.environ
        assert "preexec_fn" not in kwargs

    def test_toggle_threads_env_and_credentials_to_picker(
        self, state_file, monkeypatch,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        chown = mock.Mock()
        monkeypatch.setattr(os, "chown", chown)
        picker = mock.Mock(return_value="win-1")

        result = tw.toggle_target_window(
            state_file=state_file,
            picker=picker,
            env=self.ENV,
            user_uid=1000,
            user_gid=1000,
        )

        assert result == "win-1"
        picker.assert_called_once_with(
            env=self.ENV, user_uid=1000, user_gid=1000,
        )
        chown.assert_called_once_with(state_file, 1000, 1000)
        assert tw.load_target_window(state_file) == "win-1"


class TestRootOwnedBindingClearing:
    def test_root_save_hands_binding_to_desktop_user(
        self, state_file, monkeypatch,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        chown = mock.Mock()
        monkeypatch.setattr(os, "chown", chown)

        tw.save_target_window(
            "win-1", state_file, user_uid=1000, user_gid=1000,
        )

        chown.assert_called_once_with(state_file, 1000, 1000)
        # The demoted Coordinator can read the binding regardless of the
        # root process's umask.
        assert tw.load_target_window(state_file) == "win-1"

    def test_user_service_save_does_not_chown(
        self, state_file, monkeypatch,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        chown = mock.Mock()
        monkeypatch.setattr(os, "chown", chown)

        tw.save_target_window(
            "win-1", state_file, user_uid=1000, user_gid=1000,
        )

        chown.assert_not_called()

    @pytest.mark.parametrize("key_listener_euid", [0, 1000])
    def test_binding_saved_in_both_modes_is_clearable_by_demoted_coordinator(
        self, state_file, monkeypatch, key_listener_euid,
    ):
        monkeypatch.setattr(os, "geteuid", lambda: key_listener_euid)
        monkeypatch.setattr(os, "chown", mock.Mock())
        picker = mock.Mock(return_value="win-1")

        tw.toggle_target_window(
            state_file=state_file,
            picker=picker,
            env={"DISPLAY": ":0"},
            user_uid=1000,
            user_gid=1000,
        )
        assert tw.load_target_window(state_file) == "win-1"

        # The Coordinator runs demoted as the desktop user.
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        tw.clear_target_window(state_file)

        assert tw.load_target_window(state_file) is None
        assert not os.path.exists(state_file)

    def test_clear_rewrites_disarmed_if_root_owned_unlink_denied(
        self, state_file, monkeypatch,
    ):
        tw.save_target_window("win-1", state_file)
        monkeypatch.setattr(
            os, "remove",
            mock.Mock(side_effect=PermissionError("Operation not permitted")),
        )

        # Must not raise PermissionError, and must not leave a stale binding.
        tw.clear_target_window(state_file)

        assert tw.load_target_window(state_file) is None

    def test_clear_never_raises_when_fallback_write_also_denied(
        self, state_file, monkeypatch,
    ):
        tw.save_target_window("win-1", state_file)
        monkeypatch.setattr(
            os, "remove",
            mock.Mock(side_effect=PermissionError("Operation not permitted")),
        )
        monkeypatch.setattr(
            tw, "save_target_window",
            mock.Mock(side_effect=PermissionError("Operation not permitted")),
        )

        tw.clear_target_window(state_file)  # must not raise
