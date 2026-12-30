"""Target Window arm/disarm toggle (#15).

Pressing Alt + the existing trigger key opens KWin's native window
picker and arms Auto-Paste on the chosen Target Window; pressing the
same combination again disarms Auto-Paste and returns delivery to the
default focused-window typing.  Cancelling the picker leaves Auto-Paste
disarmed.

This module only tracks the *binding* (which window is armed, and
persisting that across service restarts).  Delivering text INTO the
armed Target Window is Auto-Paste itself (#16) — see
``transcript_delivery.py`` and
``docs/adr/0003-auto-paste-via-focus-swap.md``.

The Key Listener invokes ``toggle_target_window`` on a background
thread (see ``servers/key_listener.py``) so opening the interactive
KWin picker never blocks recording or typing.
"""

import json
import logging
import os
import subprocess

logger = logging.getLogger(__name__)

DEFAULT_STATE_FILE = "/tmp/stt_target_window_state.json"

_CANCELLED_UUID = "00000000-0000-0000-0000-000000000000"


def load_target_window(state_file=DEFAULT_STATE_FILE):
    """Return the armed Target Window identifier, or None if disarmed.

    Reads from *state_file* so the binding persists across process or
    service restarts.  Missing or corrupt state is treated as
    disarmed — never raises.
    """
    try:
        with open(state_file) as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError, OSError):
        return None
    window_id = data.get("window_id") if isinstance(data, dict) else None
    return window_id or None


def save_target_window(window_id, state_file=DEFAULT_STATE_FILE):
    """Persist *window_id* as the armed Target Window."""
    with open(state_file, "w") as f:
        json.dump({"window_id": window_id}, f)


def clear_target_window(state_file=DEFAULT_STATE_FILE):
    """Disarm — remove any persisted Target Window binding."""
    try:
        os.remove(state_file)
    except FileNotFoundError:
        pass


def pick_window_via_kwin(runner=subprocess.run):
    """Invoke KWin's native interactive window picker.

    Returns the chosen window's stable identifier (KWin's window UUID,
    a string) or ``None`` if the user cancels the picker.

    *runner* is injectable for tests; defaults to ``subprocess.run``
    and is expected to behave like it (accepts the same kwargs, returns
    an object with ``.returncode``/``.stdout``/``.stderr``).
    """
    try:
        result = runner(
            [
                "qdbus6",
                "org.kde.KWin",
                "/KWin",
                "org.kde.KWin.queryWindowInfo",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:
        logger.error("KWin window picker failed to run: %s", exc)
        return None

    if result.returncode != 0:
        logger.error(
            "KWin window picker exited %s: %s",
            result.returncode, (result.stderr or "").strip(),
        )
        return None

    uuid = _parse_uuid(result.stdout or "")
    if uuid is None or uuid == _CANCELLED_UUID:
        return None
    return uuid


def _parse_uuid(output):
    """Pull a ``uuid: <value>`` line out of qdbus's queryWindowInfo output."""
    for line in output.splitlines():
        line = line.strip()
        if line.lower().startswith("uuid:"):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def toggle_target_window(state_file=DEFAULT_STATE_FILE, picker=pick_window_via_kwin):
    """Toggle the Target Window arm/disarm state.

    If a Target Window is currently armed, disarms it (back to the
    default focused-window typing). If disarmed, opens *picker*; choosing
    a window arms it, cancelling leaves it disarmed.

    Returns the new state: the armed window id, or ``None`` when
    disarmed.
    """
    current = load_target_window(state_file)
    if current is not None:
        clear_target_window(state_file)
        logger.info("Target Window disarmed")
        return None

    window_id = picker()
    if window_id is None:
        logger.info("Target Window picker cancelled — staying disarmed")
        return None

    save_target_window(window_id, state_file)
    logger.info("Target Window armed: %s", window_id)
    return window_id
