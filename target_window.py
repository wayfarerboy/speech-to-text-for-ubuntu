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

import config

logger = logging.getLogger(__name__)

# Single source of truth for the persisted binding path lives in config;
# do not hardcode a second copy here.
DEFAULT_STATE_FILE = config.TARGET_WINDOW_STATE_FILE

_CANCELLED_UUID = "00000000-0000-0000-0000-000000000000"


def _run_for_user(runner, cmd, env, user_uid, user_gid, **kwargs):
    """Run *cmd* with the desktop-session *env*, demoting when needed.

    Mirrors ``TextTyper._run_as_user`` and ``auto_paste._run_for_user``:
    only demote when the target desktop user differs from the current
    effective user (e.g. the Key Listener runs as root but the desktop
    session belongs to a regular user).
    """
    popen_kwargs = {"env": env}
    popen_kwargs.update(kwargs)
    if (
        user_uid is not None
        and user_gid is not None
        and os.geteuid() != user_uid
    ):
        def _drop():
            os.setgid(user_gid)
            os.setuid(user_uid)

        popen_kwargs["preexec_fn"] = _drop
    return runner(cmd, **popen_kwargs)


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


def save_target_window(
    window_id,
    state_file=DEFAULT_STATE_FILE,
    user_uid=None,
    user_gid=None,
):
    """Persist *window_id* as the armed Target Window.

    When the binding is written by a different user than the desktop
    user (the root-run Key Listener mode), hand ownership of the state
    file to the desktop user.  The Coordinator runs demoted as that
    user, and a sticky ``/tmp`` would otherwise prevent it from
    updating or removing a root-owned binding.
    """
    with open(state_file, "w") as f:
        json.dump({"window_id": window_id}, f)

    if user_uid is not None and os.geteuid() != user_uid:
        try:
            os.chown(
                state_file,
                user_uid,
                user_gid if user_gid is not None else -1,
            )
        except OSError as exc:
            logger.debug(
                "Could not hand Target Window binding %s to uid %s: %s",
                state_file, user_uid, exc,
            )
    try:
        # Ensure the demoted Coordinator can at least read the binding
        # even when the root-run Key Listener had a restrictive umask.
        os.chmod(state_file, 0o644)
    except OSError:
        pass


def clear_target_window(state_file=DEFAULT_STATE_FILE):
    """Disarm — remove any persisted Target Window binding.

    A binding written by a root-run Key Listener into sticky ``/tmp``
    cannot be unlinked by the demoted Coordinator.  New bindings are
    handed to the desktop user on save, but for any pre-existing
    root-owned file fall back to rewriting it as disarmed so no stale
    binding remains and clearing never raises ``PermissionError``.
    """
    try:
        os.remove(state_file)
    except FileNotFoundError:
        pass
    except PermissionError:
        try:
            save_target_window(None, state_file)
        except OSError as exc:
            logger.debug(
                "Could not neutralize Target Window binding %s: %s",
                state_file, exc,
            )


def pick_window_via_kwin(
    runner=subprocess.run,
    env=None,
    user_uid=None,
    user_gid=None,
):
    """Invoke KWin's native interactive window picker.

    Returns the chosen window's stable identifier (KWin's window UUID,
    a string) or ``None`` if the user cancels the picker.

    *runner* is injectable for tests; defaults to ``subprocess.run``
    and is expected to behave like it (accepts the same kwargs, returns
    an object with ``.returncode``/``.stdout``/``.stderr``).  *env* is
    the desktop-session environment and *user_uid*/*user_gid* describe
    the desktop user; when the caller's effective uid differs the
    query is demoted to that user, matching TextTyper and Auto-Paste.
    """
    run_env = env if env is not None else os.environ
    try:
        result = _run_for_user(
            runner,
            [
                "qdbus6",
                "org.kde.KWin",
                "/KWin",
                "org.kde.KWin.queryWindowInfo",
            ],
            run_env,
            user_uid,
            user_gid,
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


def toggle_target_window(
    state_file=DEFAULT_STATE_FILE,
    picker=pick_window_via_kwin,
    env=None,
    user_uid=None,
    user_gid=None,
):
    """Toggle the Target Window arm/disarm state.

    If a Target Window is currently armed, disarms it (back to the
    default focused-window typing). If disarmed, opens *picker*; choosing
    a window arms it, cancelling leaves it disarmed.  *env*/*user_uid*/
    *user_gid* are threaded to the picker's KWin query (and the saved
    binding's ownership) so a root-run Key Listener can reach the
    desktop user's KWin session.

    Returns the new state: the armed window id, or ``None`` when
    disarmed.
    """
    current = load_target_window(state_file)
    if current is not None:
        clear_target_window(state_file)
        logger.info("Target Window disarmed")
        return None

    picker_kwargs = {}
    if env is not None:
        picker_kwargs["env"] = env
    if user_uid is not None:
        picker_kwargs["user_uid"] = user_uid
    if user_gid is not None:
        picker_kwargs["user_gid"] = user_gid
    window_id = picker(**picker_kwargs) if picker_kwargs else picker()
    if window_id is None:
        logger.info("Target Window picker cancelled — staying disarmed")
        return None

    save_target_window(
        window_id,
        state_file,
        user_uid=user_uid,
        user_gid=user_gid,
    )
    logger.info("Target Window armed: %s", window_id)
    return window_id
