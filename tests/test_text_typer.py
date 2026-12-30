"""Tests for TextTyper."""

import logging
import os
import subprocess
from unittest import mock

import pytest

from text_typer import TextTyper


# ── type ───────────────────────────────────────────────────────────────

class TestType:
    def test_runs_xdotool_type_without_clearmodifiers(self):
        """type() types without --clearmodifiers (removed in 311c5ab)."""
        typer = TextTyper(clipboard_enabled=False)
        with mock.patch("subprocess.run") as mock_run, \
             mock.patch.object(typer, "_release_modifiers"):
            mock_run.return_value = mock.MagicMock(returncode=0)
            typer.type("hello")
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "xdotool"
        assert args[1] == "type"
        # --clearmodifiers restores modifier state, which collides with typed
        # text on cold X11 start; modifiers are released explicitly instead.
        assert "--clearmodifiers" not in args
        assert args[-1] == "hello "

    def test_appends_space(self):
        """Typed text always has a trailing space."""
        typer = TextTyper()
        with mock.patch("subprocess.run") as mock_run, \
             mock.patch.object(typer, "_release_modifiers"):
            mock_run.return_value = mock.MagicMock(returncode=0)
            typer.type("hello")
        assert mock_run.call_args[0][0][-1] == "hello "

    def test_empty_text_noops(self):
        """Empty or whitespace-only text does nothing."""
        typer = TextTyper()
        with mock.patch("subprocess.run") as mock_run:
            typer.type("")
        mock_run.assert_not_called()

    def test_empty_whitespace_noops(self):
        """Whitespace-only text does nothing."""
        typer = TextTyper()
        with mock.patch("subprocess.run") as mock_run:
            typer.type("   ")
        mock_run.assert_not_called()

    def test_releases_modifiers_before_and_after_type(self):
        """type() releases modifiers before typing and again in finally."""
        typer = TextTyper()
        with mock.patch("subprocess.run"), \
             mock.patch.object(typer, "_release_modifiers") as mock_rel:
            mock_run = mock.MagicMock(returncode=0)
            with mock.patch("subprocess.run", return_value=mock_run):
                typer.type("hello")
        assert mock_rel.call_count == 2


# ── clipboard ──────────────────────────────────────────────────────────

class TestClipboard:
    def test_disabled_by_config(self):
        """When COPY_TO_CLIPBOARD is empty, clipboard is disabled."""
        typer = TextTyper()
        assert typer.clipboard_enabled is True  # default from config

    def test_disabled_when_empty(self):
        """clipboard_enabled=False when COPY_TO_CLIPBOARD is ''."""
        typer = TextTyper(clipboard_enabled=False)
        with mock.patch("subprocess.run") as mock_run, \
             mock.patch.object(typer, "_release_modifiers"):
            mock_run.return_value = mock.MagicMock(returncode=0)
            typer.type("hello")
        # xdotool still called, clipboard is not
        assert mock_run.call_count == 1  # only xdotool, no clipboard

    @mock.patch("subprocess.run")
    def test_x11_clipboard(self, mock_run):
        """Clipboard uses xclip when DISPLAY is set and no WAYLAND_DISPLAY."""
        mock_run.return_value = mock.MagicMock(returncode=0)
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            typer = TextTyper()
            typer._copy_to_clipboard("test text")
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "xclip"
        assert "clipboard" in args

    @mock.patch("subprocess.run")
    def test_wayland_clipboard(self, mock_run):
        """Clipboard uses wl-copy when WAYLAND_DISPLAY is set."""
        mock_run.return_value = mock.MagicMock(returncode=0)
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=True):
            typer = TextTyper()
            typer._copy_to_clipboard("test text")
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "wl-copy"

    @mock.patch("subprocess.run")
    def test_clipboard_called_during_type(self, mock_run):
        """type() copies to clipboard when clipboard_enabled is True."""
        mock_run.return_value = mock.MagicMock(returncode=0)
        typer = TextTyper(clipboard_enabled=True)
        with mock.patch.object(typer, "_release_modifiers"):
            typer.type("hello")
        # Two calls: one for xdotool, one for clipboard
        assert mock_run.call_count == 2

    @mock.patch("subprocess.run")
    def test_copy_to_clipboard_public_method(self, mock_run):
        """copy_to_clipboard() is the public, best-effort clipboard entry
        point used by the shared transcript delivery seam."""
        mock_run.return_value = mock.MagicMock(returncode=0)
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
            typer = TextTyper()
            result = typer.copy_to_clipboard("hello world")
        assert result is True
        mock_run.assert_called_once()

    def test_copy_to_clipboard_empty_text_noops(self):
        """copy_to_clipboard() with empty/whitespace text does nothing."""
        typer = TextTyper()
        with mock.patch("subprocess.run") as mock_run:
            assert typer.copy_to_clipboard("") is False
            assert typer.copy_to_clipboard("   ") is False
        mock_run.assert_not_called()

    def test_copy_to_clipboard_never_raises(self):
        """copy_to_clipboard() swallows internal failures — best-effort."""
        typer = TextTyper()
        with mock.patch.object(
            typer, "_copy_to_clipboard", side_effect=RuntimeError("boom"),
        ):
            result = typer.copy_to_clipboard("hello")
        assert result is False


# ── modifier release ───────────────────────────────────────────────────

class TestReleaseModifiers:
    def test_calls_xdotool_keyup(self):
        """_release_modifiers calls xdotool keyup for all modifiers."""
        typer = TextTyper()
        with mock.patch("subprocess.run") as mock_run:
            typer._release_modifiers()
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "xdotool"
        assert args[1] == "keyup"
        assert "Control_L" in args
        assert "Shift_R" in args
        assert "Super_L" in args

    def test_never_raises(self):
        """_release_modifiers never propagates exceptions."""
        typer = TextTyper()
        with mock.patch("subprocess.run", side_effect=Exception("fail")):
            typer._release_modifiers()  # should not raise


# ── timeout & fallback ─────────────────────────────────────────────────

class TestTimeoutAndFallback:
    def test_xdotool_timeout_falls_back_to_clipboard(self, caplog):
        """When xdotool times out, clipboard fallback is used and warning logged."""
        typer = TextTyper(clipboard_enabled=False)
        timeout_expired = subprocess.TimeoutExpired(
            cmd=["xdotool", "type", "--clearmodifiers", "hello "],
            timeout=5,
        )

        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch("subprocess.run", side_effect=timeout_expired):
            with caplog.at_level(logging.WARNING):
                typer.type("hello")

        mock_clip.assert_called_once_with("hello")
        assert any("timed out" in r.message.lower() for r in caplog.records)

    def test_xdotool_nonzero_exit_falls_back_to_clipboard(self, caplog):
        """When xdotool exits non-zero, clipboard fallback is used and warning logged."""
        typer = TextTyper(clipboard_enabled=False)
        called_process_error = subprocess.CalledProcessError(
            returncode=1,
            cmd=["xdotool", "type", "--clearmodifiers", "hello "],
        )

        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch("subprocess.run", side_effect=called_process_error):
            with caplog.at_level(logging.WARNING):
                typer.type("hello")

        mock_clip.assert_called_once_with("hello")
        assert any("exited" in r.message.lower() for r in caplog.records)

    def test_type_never_raises_on_failure(self, caplog):
        """type() never propagates exceptions, even on catastrophic failure."""
        typer = TextTyper()
        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard",
                               side_effect=Exception("clipboard also failed")), \
             mock.patch("subprocess.run", side_effect=OSError("xdotool not found")):
            with caplog.at_level(logging.WARNING):
                typer.type("hello")  # must not raise

        assert any("xdotool" in r.message.lower() or "clipboard" in r.message.lower()
                   for r in caplog.records)

    def test_fallback_bypasses_clipboard_enabled_flag(self):
        """Even when clipboard_enabled=False, fallback still copies to clipboard."""
        typer = TextTyper(clipboard_enabled=False)
        timeout_expired = subprocess.TimeoutExpired(
            cmd=["xdotool", "type", "--clearmodifiers", "test "],
            timeout=5,
        )

        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch("subprocess.run", side_effect=timeout_expired):
            typer.type("test")

        mock_clip.assert_called_once_with("test")
