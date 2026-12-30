"""TranscriptDelivery — single transcript delivery seam.

Shared by streaming (``push_to_talk_session_streaming.py``) and
non-streaming / coordinator (``scripts/stt_coordinator.py``) push-to-talk
paths so both make the exact same delivery decision for a completed
Transcription Session.

See ADR 0003 (``docs/adr/0003-auto-paste-via-focus-swap.md``) and
GLOSSARY.md for Target Window / Auto-Paste.

Behaviour:

- No Target Window armed (the default, and the only mode this seam
  implements today): the transcript is copied to the clipboard,
  best-effort, and the focused window is left completely untouched —
  nothing is typed.
- Target Window armed: reserved for Auto-Paste (#15 arm/disarm, #16
  delivery into the Target Window); until those land this seam falls
  back to the existing ``TextTyper.type`` behaviour.

Continuous Feed Sessions never construct or call this seam — they are
unaffected by it.
"""

import logging

logger = logging.getLogger(__name__)


class TranscriptDelivery:
    """Decide how to deliver a Transcription Session's transcript.

    Interface: ``deliver(text)``.
    """

    def __init__(self, typer, target_window_provider=None):
        self._typer = typer
        # Callable returning the armed Target Window, or None when
        # disarmed.  Defaults to "always disarmed" until the arm/disarm
        # toggle (#15) lands.
        self._target_window_provider = target_window_provider or (lambda: None)

    def deliver(self, text):
        """Deliver *text* for a completed Transcription Session.

        With no Target Window armed, copies *text* to the clipboard
        only — best-effort, never raises, never types into the focused
        window.  Empty/whitespace-only text is a no-op.
        """
        text = (text or "").strip()
        if not text:
            return

        target_window = self._target_window_provider()
        if target_window is None:
            self._clipboard_only(text)
            return

        # Target Window armed: Auto-Paste (#16) is not yet implemented
        # on this seam — fall back to the existing typer behaviour.
        self._typer.type(text)

    def _clipboard_only(self, text):
        """Copy *text* to the clipboard. Best-effort, never raises."""
        try:
            self._typer.copy_to_clipboard(text)
        except Exception as exc:
            logger.warning("Clipboard-only delivery failed: %s", exc)
