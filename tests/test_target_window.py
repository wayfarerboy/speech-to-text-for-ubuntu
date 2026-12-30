"""Tests for target_window.py — arm/disarm toggle (#15)."""

import json
from unittest import mock

import pytest

import target_window as tw


@pytest.fixture
def state_file(tmp_path):
    return str(tmp_path / "target_window_state.json")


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
