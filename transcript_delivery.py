"""TranscriptDelivery — single transcript delivery seam.

Shared by streaming (``push_to_talk_session_streaming.py``) and
non-streaming / coordinator (``scripts/stt_coordinator.py``) push-to-talk
paths so both make the exact same delivery decision for a completed
Transcription Session.

See ADR 0003 (``docs/adr/0003-auto-paste-via-focus-swap.md``) and
GLOSSARY.md for Target Window / Auto-Paste.

Behaviour:

- No Target Window armed (the default): the transcript is copied to the
  clipboard, best-effort, and the focused window is left completely
  untouched — nothing is typed.
- Target Window armed: the transcript is copied to the clipboard, then
  Auto-Paste (``auto_paste.py``) briefly focuses the Target Window, types
  the transcript, sends Return after a clean non-empty type, and restores
  the previously focused window.  A closed Target Window clears the
  binding and falls back to clipboard-only.

Continuous Feed Sessions never construct or call this seam — they are
unaffected by it.
"""

import logging
import os

import config
import target_window
from auto_paste import AutoPaste

logger = logging.getLogger(__name__)


def clear_target_window(state_file=None):
    """Clear the persisted Target Window binding (disarm)."""
    if state_file is None:
        state_file = config.TARGET_WINDOW_STATE_FILE
    target_window.clear_target_window(state_file)


def _default_clear_target_window():
    clear_target_window(config.TARGET_WINDOW_STATE_FILE)


class TranscriptDelivery:
    """Decide how to deliver a Transcription Session's transcript.

    Interface: ``deliver(text)``.
    """

    def __init__(
        self,
        typer,
        target_window_provider=None,
        auto_paste=None,
        clear_target_window=None,
        env=None,
        user_uid=None,
        user_gid=None,
    ):
        self._typer = typer
        # Callable returning the armed Target Window, or None when
        # disarmed.
        self._target_window_provider = target_window_provider or (lambda: None)
        self._clear_target_window = (
            clear_target_window
            if clear_target_window is not None
            else _default_clear_target_window
        )
        self._env = env or os.environ
        self._auto_paste = (
            auto_paste
            if auto_paste is not None
            else AutoPaste(
                clear_target_window=self._clear_target_window,
                env=self._env,
                user_uid=user_uid,
                user_gid=user_gid,
            )
        )

    def deliver(self, text):
        """Deliver *text* for a completed Transcription Session.

        Empty/whitespace-only text is a no-op.  With no Target Window
        armed, copies *text* to the clipboard only — best-effort, never
        raises, never types into the focused window.  With a Target
        Window armed, also runs Auto-Paste.  Never raises.
        """
        text = (text or "").strip()
        if not text:
            return

        try:
            target_window_id = self._target_window_provider()
        except Exception as exc:
            logger.warning(
                "Target Window lookup failed: %s — falling back to "
                "clipboard-only",
                exc,
            )
            target_window_id = None

        # Clipboard is copied unconditionally and before any focus swap so
        # the full transcript remains available on every delivery path.
        self._clipboard_only(text)
        if target_window_id is None:
            return

        try:
            self._auto_paste.deliver(text, target_window_id)
        except Exception as exc:
            logger.warning(
                "Auto-Paste to Target Window %s failed: %s — falling back "
                "to clipboard-only",
                target_window_id, exc,
            )

    def _clipboard_only(self, text):
        """Copy *text* to the clipboard. Best-effort, never raises."""
        try:
            self._typer.copy_to_clipboard(text)
        except Exception as exc:
            logger.warning("Clipboard-only delivery failed: %s", exc)
