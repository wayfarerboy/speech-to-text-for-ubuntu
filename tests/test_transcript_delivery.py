"""Tests for TranscriptDelivery — the shared transcript delivery seam."""

import subprocess
from unittest import mock

from text_typer import TextTyper
from transcript_delivery import TranscriptDelivery
from tests.fake_adapters import FakeTyper


class TestNoTargetWindowArmed:
    def test_types_into_focused_window_by_default(self):
        """No Target Window armed: types the transcript via the Inputter."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("hello world")

        assert typer.texts == ["hello world"]

    def test_default_provider_types_into_focused_window(self):
        """With no provider given, the seam defaults to focused-window typing."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("some text")

        assert typer.texts == ["some text"]

    def test_empty_text_noops(self):
        """Empty/whitespace-only text delivers nothing at all."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("")
        delivery.deliver("   ")
        delivery.deliver(None)

        assert typer.copied == []
        assert typer.texts == []

    def test_typing_failure_falls_back_to_clipboard(self):
        """A typing exception from the Inputter falls back to the clipboard."""
        typer = FakeTyper()
        typer.type = mock.MagicMock(
            side_effect=RuntimeError("xdotool crashed")
        )
        typer.copy_to_clipboard = mock.MagicMock(return_value=True)
        delivery = TranscriptDelivery(typer)

        # Must not raise.
        delivery.deliver("hello world")

        typer.type.assert_called_once_with("hello world")
        typer.copy_to_clipboard.assert_called_once_with("hello world")

    def test_clipboard_copy_failure_never_raises(self):
        """Clipboard fallback is best-effort — a failure must not propagate."""
        typer = FakeTyper()
        typer.type = mock.MagicMock(
            side_effect=RuntimeError("xdotool crashed")
        )
        typer.copy_to_clipboard = mock.MagicMock(
            side_effect=RuntimeError("clipboard tool missing")
        )
        delivery = TranscriptDelivery(typer)

        # Must not raise.
        delivery.deliver("hello world")

        typer.copy_to_clipboard.assert_called_once_with("hello world")


class TestDefaultFocusedWindowTypingWithTextTyper:
    def test_copy_to_clipboard_enabled_copies_alongside_typing(self):
        """COPY_TO_CLIPBOARD enabled: types and copies to clipboard."""
        typer = TextTyper(clipboard_enabled=True)
        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch(
                 "subprocess.run", return_value=mock.MagicMock(returncode=0),
             ) as mock_run:
            TranscriptDelivery(typer).deliver("hello world")

        mock_clip.assert_called_once_with("hello world")
        assert mock_run.call_count == 1
        args = mock_run.call_args[0][0]
        assert args[:2] == ["xdotool", "type"]
        assert args[-1] == "hello world "

    def test_copy_to_clipboard_disabled_skips_clipboard_on_success(self):
        """COPY_TO_CLIPBOARD disabled: types without a clipboard copy."""
        typer = TextTyper(clipboard_enabled=False)
        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch(
                 "subprocess.run", return_value=mock.MagicMock(returncode=0),
             ) as mock_run:
            TranscriptDelivery(typer).deliver("hello world")

        mock_clip.assert_not_called()
        assert mock_run.call_count == 1

    def test_typing_failure_falls_back_to_clipboard(self):
        """xdotool failure during default typing still copies to clipboard."""
        typer = TextTyper(clipboard_enabled=False)
        failure = subprocess.CalledProcessError(
            1, ["xdotool", "type", "hello world "],
        )
        with mock.patch.object(typer, "_release_modifiers"), \
             mock.patch.object(typer, "_copy_to_clipboard") as mock_clip, \
             mock.patch("subprocess.run", side_effect=failure):
            TranscriptDelivery(typer).deliver("hello world")

        mock_clip.assert_called_once_with("hello world")


class TestTargetWindowArmed:
    def test_armed_target_window_copies_then_auto_pastes(self):
        """When a Target Window is armed, delivery copies to the clipboard
        and delegates to Auto-Paste (#16).
        """
        typer = FakeTyper()
        auto_paste = mock.Mock()
        delivery = TranscriptDelivery(
            typer,
            target_window_provider=lambda: "win-1",
            auto_paste=auto_paste,
        )

        delivery.deliver("hello world")

        assert typer.copied == ["hello world"]
        assert typer.texts == []
        auto_paste.deliver.assert_called_once_with("hello world", "win-1")
