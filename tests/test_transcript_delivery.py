"""Tests for TranscriptDelivery — the shared transcript delivery seam."""

from unittest import mock

import pytest

from transcript_delivery import TranscriptDelivery
from tests.fake_adapters import FakeTyper


class TestNoTargetWindowArmed:
    def test_copies_to_clipboard_only(self):
        """No Target Window armed: clipboard copy, nothing typed."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("hello world")

        assert typer.copied == ["hello world"]
        assert typer.texts == []

    def test_default_provider_is_disarmed(self):
        """With no provider given, the seam defaults to disarmed."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("some text")

        assert typer.copied == ["some text"]
        assert typer.texts == []

    def test_empty_text_noops(self):
        """Empty/whitespace-only text delivers nothing at all."""
        typer = FakeTyper()
        delivery = TranscriptDelivery(typer)

        delivery.deliver("")
        delivery.deliver("   ")
        delivery.deliver(None)

        assert typer.copied == []
        assert typer.texts == []

    def test_clipboard_copy_failure_never_raises(self):
        """Clipboard copy is best-effort — a failure must not propagate."""
        typer = FakeTyper()
        typer.copy_to_clipboard = mock.MagicMock(
            side_effect=RuntimeError("clipboard tool missing")
        )
        delivery = TranscriptDelivery(typer)

        # Must not raise.
        delivery.deliver("hello world")

        typer.copy_to_clipboard.assert_called_once_with("hello world")
        assert typer.texts == []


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
