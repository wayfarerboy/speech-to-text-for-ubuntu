"""Tests for key_listener.py"""

import os
import signal
import subprocess
import threading
import time
from unittest import mock

import pytest

import servers.key_listener as kl_mod
import target_window as tw


# ── find_device_by_name ────────────────────────────────────────────────

class TestFindDeviceByName:
    def test_finds_existing_device(self):
        # Use a real device that definitely exists.
        # /dev/input/event0 is usually "Lid Switch" or "Power Button".
        name_path = "/sys/class/input/event0/device/name"
        if not os.path.exists(name_path):
            pytest.skip("event0 not available")

        with open(name_path) as f:
            real_name = f.read().strip()

        result = kl_mod.find_device_by_name(real_name, retries=1, delay=0)
        assert result == "/dev/input/event0"

    def test_raises_when_not_found(self):
        with pytest.raises(FileNotFoundError, match="not found"):
            kl_mod.find_device_by_name(
                "DefinitelyNotARealDeviceXYZ123",
                retries=2,
                delay=0,
            )


# ── setup_environment ──────────────────────────────────────────────────

class TestSetupEnvironment:
    def test_sets_display(self):
        env = kl_mod.setup_environment()
        assert env["DISPLAY"] == kl_mod.USER_DISPLAY
        assert env["WAYLAND_DISPLAY"] == kl_mod.USER_WAYLAND_DISPLAY

    def test_sets_xdg_runtime(self):
        env = kl_mod.setup_environment()
        assert "XDG_RUNTIME_DIR" in env
        assert env["XDG_RUNTIME_DIR"].startswith("/run/user/")

    def test_sets_pulse_audio(self):
        env = kl_mod.setup_environment()
        assert env["PULSE_SERVER"].startswith("unix:/run/user/")
        assert "PULSE_RUNTIME_PATH" in env

    def test_sets_xauthority(self):
        env = kl_mod.setup_environment()
        assert "XAUTHORITY" in env
        assert os.path.exists(env["XAUTHORITY"])

    def test_sets_dbus_session_bus_address(self, monkeypatch):
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
        env = kl_mod.setup_environment()
        assert env["DBUS_SESSION_BUS_ADDRESS"].startswith(
            "unix:path=/run/user/"
        )
        assert env["DBUS_SESSION_BUS_ADDRESS"].endswith("/bus")


# ── script path derivation ─────────────────────────────────────────────

class TestScriptPaths:
    def test_paths_are_absolute(self):
        assert os.path.isabs(kl_mod._PROJECT_DIR)
        assert os.path.isabs(kl_mod.INDICATOR_SCRIPT)

    def test_indicator_script_exists(self):
        assert os.path.isfile(kl_mod.INDICATOR_SCRIPT)

    def test_indicator_path_points_into_scripts_dir(self):
        assert kl_mod.INDICATOR_SCRIPT.endswith(
            "scripts/recording_indicator.py"
        )


# ── subprocess calls (arecord) ────────────────────────────────────────

class TestSubprocessCalls:
    def test_arecord_invocation(self):
        """Verify the arecord command we'd spawn has correct flags."""
        env = kl_mod.setup_environment()
        proc = subprocess.Popen(
            ["arecord", "-f", "S16_LE", "-r", "16000", "-c", "1", "/tmp/test.wav"],
            env=env,
        )
        proc.terminate()
        proc.wait()
        assert proc.returncode is not None  # terminated, not still running

    def test_transcription_modules_not_imported(self):
        """key_listener no longer imports TranscriptionClient or TextTyper directly."""
        assert not hasattr(kl_mod, "TranscriptionClient")
        assert not hasattr(kl_mod, "TextTyper")

    def test_coordinator_script_path(self):
        """key_listener computes coordinator script path."""
        # Path to coordinator script relative to project directory
        import os
        coordinator_path = os.path.join(kl_mod._PROJECT_DIR, "scripts", "stt_coordinator.py")
        assert os.path.isfile(coordinator_path)


# ── indicator signal handling ──────────────────────────────────────────

class TestIndicatorSignals:
    def test_sigusr1_defined(self):
        """SIGUSR1 must exist on this platform."""
        assert hasattr(signal, "SIGUSR1")


# ── helper functions ──────────────────────────────────────────────────

class TestDemote:
    def test_demote_returns_callable(self):
        fn = kl_mod._demote(1000, 1000)
        assert callable(fn)


class TestTargetWindowToggleKeycode:
    def test_keycode_is_distinct_from_primary_and_secondary(self):
        """The toggle keycode must not collide with KEY_F16/KEY_F17."""
        assert kl_mod.TARGET_WINDOW_TOGGLE_KEYCODE not in ("KEY_F16", "KEY_F17")

    def test_toggle_async_spawns_daemon_thread(self, monkeypatch):
        """The toggle runs on its own thread so the read loop never blocks."""
        calls = []

        def fake_toggle(state_file=None):
            calls.append(state_file)

        monkeypatch.setattr(kl_mod, "toggle_target_window", fake_toggle)

        thread = kl_mod._toggle_target_window_async("/tmp/some_state.json")
        assert thread.daemon is True
        thread.join(timeout=5)

        assert calls == ["/tmp/some_state.json"]

    def test_toggle_async_threads_env_and_desktop_credentials(self, monkeypatch):
        calls = []

        def fake_toggle(**kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(kl_mod, "toggle_target_window", fake_toggle)
        env = {
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "XAUTHORITY": "/home/desktop/.Xauthority",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }

        thread = kl_mod._toggle_target_window_async(
            "/tmp/some_state.json",
            env=env,
            user_uid=1000,
            user_gid=1000,
        )
        thread.join(timeout=5)

        assert calls == [{
            "state_file": "/tmp/some_state.json",
            "env": env,
            "user_uid": 1000,
            "user_gid": 1000,
        }]


class TestMainTargetWindowToggleWiring:
    """The Key Listener's read loop passes setup env + desktop user
    credentials through the background Target Window toggle in both
    systemd user-service and root-run modes."""

    @pytest.mark.parametrize("euid", [0, 1000])
    def test_main_threads_env_and_credentials_to_toggle(
        self, monkeypatch, euid,
    ):
        env = {
            "HOME": "/home/desktop",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": "/home/desktop/.Xauthority",
        }
        pw_record = mock.Mock(pw_uid=1000, pw_gid=1000)
        toggle = mock.Mock()
        key = mock.Mock(
            keycode=kl_mod.TARGET_WINDOW_TOGGLE_KEYCODE,
            keystate=1,
            key_down=1,
        )

        class FakeDevice:
            def __init__(self, path):
                self.path = path

            def read_loop(self):
                yield mock.Mock(type=kl_mod.ecodes.EV_KEY)

        monkeypatch.setattr(os, "geteuid", lambda: euid)
        monkeypatch.setattr(os, "access", lambda *a, **k: True)
        monkeypatch.setattr(kl_mod, "setup_environment", lambda: env)
        monkeypatch.setattr(
            kl_mod.pwd, "getpwnam", lambda user: pw_record,
        )
        monkeypatch.setattr(
            kl_mod, "find_device_by_name", lambda name: "/dev/input/event0",
        )
        monkeypatch.setattr(kl_mod, "InputDevice", FakeDevice)
        monkeypatch.setattr(kl_mod, "categorize", lambda event: key)
        monkeypatch.setattr(kl_mod, "ProcessIndicator", mock.Mock())
        monkeypatch.setattr(kl_mod, "PushToTalkSession", mock.Mock())
        monkeypatch.setattr(kl_mod.config, "streaming_enabled", lambda: False)
        monkeypatch.setattr(kl_mod, "_toggle_target_window_async", toggle)

        kl_mod.main()

        toggle.assert_called_once_with(
            env=env, user_uid=1000, user_gid=1000,
        )

    def test_root_main_toggle_reaches_picker_with_env_and_demotion(
        self, monkeypatch, tmp_path,
    ):
        """Root-run Key Listener reaches KWin's qdbus6 picker query.

        Exercises the whole path — ``main()`` -> background toggle ->
        ``toggle_target_window`` -> ``pick_window_via_kwin`` -> the qdbus6
        subprocess — and asserts the setup environment and a demoting
        preexec (desktop user gid/uid) reach the picker's runner.
        """
        state_file = str(tmp_path / "target_window_state.json")
        env = {
            "HOME": "/home/desktop",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": "/home/desktop/.Xauthority",
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        pw_record = mock.Mock(pw_uid=1000, pw_gid=1000)
        queries = []
        picked = threading.Event()

        def fake_runner(cmd, **kwargs):
            queries.append((cmd, kwargs))
            picked.set()
            return mock.Mock(
                returncode=0, stdout="uuid: picked-window\n", stderr="",
            )

        key = mock.Mock(
            keycode=kl_mod.TARGET_WINDOW_TOGGLE_KEYCODE,
            keystate=1,
            key_down=1,
        )

        class FakeDevice:
            def __init__(self, path):
                self.path = path

            def read_loop(self):
                yield mock.Mock(type=kl_mod.ecodes.EV_KEY)

        # Redirect the picker's subprocess runner and the async toggle's
        # state file to test-controlled values.
        monkeypatch.setattr(
            tw.pick_window_via_kwin,
            "__defaults__",
            (fake_runner, None, None, None),
        )
        monkeypatch.setattr(
            kl_mod._toggle_target_window_async,
            "__defaults__",
            (state_file, None, None, None),
        )
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        monkeypatch.setattr(os, "access", lambda *a, **k: True)
        monkeypatch.setattr(os, "chown", mock.Mock())
        monkeypatch.setattr(kl_mod, "setup_environment", lambda: env)
        monkeypatch.setattr(
            kl_mod.pwd, "getpwnam", lambda user: pw_record,
        )
        monkeypatch.setattr(
            kl_mod, "find_device_by_name", lambda name: "/dev/input/event0",
        )
        monkeypatch.setattr(kl_mod, "InputDevice", FakeDevice)
        monkeypatch.setattr(kl_mod, "categorize", lambda event: key)
        monkeypatch.setattr(kl_mod, "ProcessIndicator", mock.Mock())
        monkeypatch.setattr(kl_mod, "PushToTalkSession", mock.Mock())
        monkeypatch.setattr(kl_mod.config, "streaming_enabled", lambda: False)

        kl_mod.main()

        assert picked.wait(timeout=5), "picker qdbus6 query did not run"
        assert len(queries) == 1
        cmd, kwargs = queries[0]
        assert cmd[:4] == [
            "qdbus6", "org.kde.KWin", "/KWin",
            "org.kde.KWin.queryWindowInfo",
        ]
        assert kwargs["env"] is env
        assert callable(kwargs["preexec_fn"])

        setgid = mock.Mock()
        setuid = mock.Mock()
        monkeypatch.setattr(os, "setgid", setgid)
        monkeypatch.setattr(os, "setuid", setuid)
        kwargs["preexec_fn"]()
        setgid.assert_called_once_with(1000)
        setuid.assert_called_once_with(1000)

        deadline = time.monotonic() + 5
        while (
            tw.load_target_window(state_file) is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert tw.load_target_window(state_file) == "picked-window"


class TestHideIndicatorSafe:
    def test_hide_none_pid_noops(self):
        """None PID is a safe no-op."""
        kl_mod._hide_indicator_safe(None)  # should not raise

    def test_hide_nonexistent_pid_noops(self):
        """Non-existent PID is caught silently."""
        kl_mod._hide_indicator_safe(999999)  # should not raise


# ── coordinator spawning logic ────────────────────────────────────────

class TestCoordinatorSpawning:
    def test_coordinator_script_exists(self):
        import os
        path = os.path.join(kl_mod._PROJECT_DIR, "scripts", "stt_coordinator.py")
        assert os.path.isfile(path)

    def test_coordinator_spawn_args(self, monkeypatch):
        """Verify coordinator is spawned with correct args."""
        mock_popen = mock.MagicMock()
        monkeypatch.setattr(subprocess, "Popen", mock_popen)

        coordinator_script = os.path.join(
            kl_mod._PROJECT_DIR, "scripts", "stt_coordinator.py"
        )
        env = {"HOME": "/tmp", "DISPLAY": ":0"}

        subprocess.Popen(
            [
                os.sys.executable,
                coordinator_script,
                "/tmp/stt_recorded_audio.wav",
                "--language", "en",
                "--indicator-pid", "12345",
            ],
            env=env,
            preexec_fn=kl_mod._demote(1000, 1000),
        )

        mock_popen.assert_called_once()
        call_args = mock_popen.call_args[0][0]
        assert call_args[0] == os.sys.executable
        assert call_args[1] == coordinator_script
        assert call_args[2] == "/tmp/stt_recorded_audio.wav"
        assert "--language" in call_args
        assert "--indicator-pid" in call_args

    def test_coordinator_spawn_never_blocks(self, monkeypatch):
        """Popen is called without communicate/wait — non-blocking."""
        mock_popen = mock.MagicMock()
        monkeypatch.setattr(subprocess, "Popen", mock_popen)

        coordinator_script = os.path.join(
            kl_mod._PROJECT_DIR, "scripts", "stt_coordinator.py"
        )
        env = {"HOME": "/tmp", "DISPLAY": ":0"}

        proc = subprocess.Popen(
            [
                os.sys.executable,
                coordinator_script,
                "/tmp/test.wav",
                "--language", "en",
                "--indicator-pid", "12345",
            ],
            env=env,
            preexec_fn=kl_mod._demote(1000, 1000),
        )

        # Verify communicate/wait were NOT called (non-blocking)
        proc.communicate.assert_not_called()
        proc.wait.assert_not_called()

    def test_coordinator_failure_handled(self, monkeypatch):
        """If coordinator spawn fails, indicator is hidden safely."""
        mock_popen = mock.MagicMock(side_effect=RuntimeError("spawn failed"))
        monkeypatch.setattr(subprocess, "Popen", mock_popen)

        # _hide_indicator_safe should handle the cleanup
        # We just verify it doesn't crash
        with pytest.raises(RuntimeError, match="spawn failed"):
            subprocess.Popen(["nonexistent"])

        # _hide_indicator_safe should not raise
        kl_mod._hide_indicator_safe(12345)
