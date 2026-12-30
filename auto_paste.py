"""Auto-Paste into an armed Target Window.

Implements the focus-swap delivery from
``docs/adr/0003-auto-paste-via-focus-swap.md``:

1. Record the currently focused window (and its virtual desktop).
2. Activate the Target Window via KWin scripting — unminimizing it and
   switching virtual desktop when needed.
3. Type the transcript with ``xdotool type`` (no trailing space).
4. Send Return with ``xdotool key Return`` only after a clean, complete,
   non-empty type.
5. Restore the previously focused window and its virtual desktop state,
   on both success and failure paths.

The clipboard copy happens before Auto-Paste in ``TranscriptDelivery``
so the full transcript remains in the clipboard even when the focus swap
or injection fails.  If the Target Window no longer exists — whether at
activation time or because it closed mid-delivery — the caller's binding
is cleared, Return is not sent, and the transcript remains in the
clipboard so the next session returns to focused-window typing.
Failure logs distinguish "target gone" from a failed focus swap and from
injection failure.
"""

import json
import logging
import os
import re
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass

import config

logger = logging.getLogger(__name__)

# KWin's scripting API has no return value for a loaded script, and
# writeConfig is not part of the KWin scripting API.  Scripts report their
# result with print() under this marker; KWin logs it to the user journal
# as ``js: STTAutoPasteResult|<nonce>|<status>|...``.
_RESULT_KEY = "STTAutoPasteResult"


@dataclass
class FocusState:
    """Previously focused window and virtual desktop, for restoration."""

    window_id: str = ""
    desktop_id: str = ""


@dataclass
class ActivationResult:
    """Outcome of trying to activate the armed Target Window."""

    activated: bool
    target_gone: bool = False
    previous: FocusState = None


class KWinError(RuntimeError):
    """KWin scripting call failed."""


def _run_for_user(runner, cmd, env, user_uid, user_gid, **kwargs):
    """Run *cmd* with the desktop-session *env*, demoting when needed.

    Mirrors ``TextTyper._run_as_user``: only demote when the target user
    differs from the current effective user (e.g. the Key Listener runs
    as root but the desktop session belongs to a regular user).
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


class KWinFocusSwapper:
    """Activate a Target Window and restore the previous focus via KWin.

    All external calls go through *runner*, which behaves like
    ``subprocess.run`` and is injectable for tests.
    """

    def __init__(
        self,
        runner=subprocess.run,
        journal_reader=None,
        timeout=None,
        result_timeout=2.0,
        poll_interval=0.02,
        env=None,
        user_uid=None,
        user_gid=None,
    ):
        self._runner = runner
        self._journal_reader = journal_reader
        self._timeout = timeout if timeout is not None else config.TYPING_TIMEOUT
        self._result_timeout = result_timeout
        self._poll_interval = poll_interval
        self._env = env or os.environ
        self._uid = user_uid
        self._gid = user_gid
        self._previous_focus = None

    @property
    def previous_focus(self):
        """Previously focused state captured for the latest activation.

        It is captured before the activation script runs and retained
        even when activation fails (result timeout, malformed result,
        or unexpected status), so callers can still restore focus.
        """
        return self._previous_focus

    def capture_focus(self):
        """Query KWin for the active window and virtual desktop.

        This is deliberately separate from the activation script's
        result channel: if the activation result never arrives or is
        unusable, this snapshot is still available for restoration.
        """
        nonce = uuid.uuid4().hex
        script = build_capture_script(_RESULT_KEY, nonce)
        since = time.time() - 2
        self._run_script(script)
        raw = self._wait_for_result(nonce, since)
        _status, prev_window, prev_desktop = _parse_result(raw, nonce)
        return FocusState(prev_window, prev_desktop)

    def activate(self, target_window_id):
        """Capture previous focus and activate *target_window_id*.

        Returns an :class:`ActivationResult`.  ``target_gone`` is true
        when KWin reports the Target Window no longer exists; in that
        case no window was activated.
        """
        self._previous_focus = None
        previous = self.capture_focus()
        self._previous_focus = previous
        nonce = uuid.uuid4().hex
        script = build_activate_script(target_window_id, _RESULT_KEY, nonce)
        since = time.time() - 2
        self._run_script(script)
        raw = self._wait_for_result(nonce, since)
        status, _prev_window, _prev_desktop = _parse_result(raw, nonce)
        if status == "activated":
            return ActivationResult(
                activated=True, target_gone=False, previous=previous,
            )
        if status == "target_gone":
            return ActivationResult(
                activated=False, target_gone=True, previous=previous,
            )
        raise KWinError("KWin reported unexpected activation status: %r" % status)

    def restore(self, state):
        """Reactivate the previously focused window and desktop state."""
        if state is None:
            return
        if not state.window_id and not state.desktop_id:
            return
        self._run_script(
            build_restore_script(state.window_id, state.desktop_id)
        )

    def window_exists(self, window_id):
        """Return True when KWin still knows about *window_id*.

        Used to detect a Target Window that disappeared after activation
        (mid-delivery), before sending Return or continuing to inject.
        """
        nonce = uuid.uuid4().hex
        script = build_window_exists_script(window_id, _RESULT_KEY, nonce)
        since = time.time() - 2
        self._run_script(script)
        raw = self._wait_for_result(nonce, since)
        return _parse_exists_result(raw, nonce)

    # ── internal ──────────────────────────────────────────────────

    def _qdbus(self, args):
        cmd = ["qdbus6", "org.kde.KWin"] + list(args)
        try:
            result = _run_for_user(
                self._runner,
                cmd,
                self._env,
                self._uid,
                self._gid,
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise KWinError("qdbus6 timed out: %s" % exc) from exc
        except Exception as exc:
            raise KWinError("qdbus6 failed: %s" % exc) from exc

        returncode = getattr(result, "returncode", 0)
        if isinstance(returncode, int) and returncode != 0:
            stderr = getattr(result, "stderr", "") or ""
            raise KWinError(
                "qdbus6 %s exited %s: %s"
                % (" ".join(args), returncode, stderr.strip())
            )
        return result

    def _run_script(self, script_source):
        """Load and run a KWin script through the scripting D-Bus API."""
        script_path = os.path.join(
            tempfile.gettempdir(),
            "stt-autopaste-%s.js" % uuid.uuid4().hex,
        )
        with open(script_path, "w") as f:
            f.write(script_source)

        try:
            loaded = self._qdbus([
                "/Scripting",
                "org.kde.kwin.Scripting.loadScript",
                script_path,
            ])
            stdout = getattr(loaded, "stdout", "") or ""
            match = re.search(r"\d+", stdout)
            if not match:
                raise KWinError(
                    "KWin did not return a script id: %r" % stdout.strip()
                )
            script_id = match.group(0)
            self._qdbus([
                "/Scripting/Script%s" % script_id,
                "org.kde.kwin.Script.run",
            ])
            # Best-effort cleanup of the temporary script.
            try:
                self._qdbus([
                    "/Scripting/Script%s" % script_id,
                    "org.kde.kwin.Script.stop",
                ])
            except Exception:
                pass
        finally:
            try:
                os.remove(script_path)
            except OSError:
                pass

    def _journal_output(self, since):
        """Return printed KWin script output logged since *since*."""
        if self._journal_reader is not None:
            return self._journal_reader(since)
        cmd = [
            "journalctl",
            "--user",
            "--since",
            "@%d" % int(since),
            "--no-pager",
            "-o",
            "cat",
        ]
        try:
            result = _run_for_user(
                self._runner,
                cmd,
                self._env,
                self._uid,
                self._gid,
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise KWinError("journalctl timed out: %s" % exc) from exc
        except Exception as exc:
            raise KWinError("journalctl failed: %s" % exc) from exc
        returncode = getattr(result, "returncode", 0)
        if isinstance(returncode, int) and returncode != 0:
            stderr = getattr(result, "stderr", "") or ""
            raise KWinError(
                "journalctl exited %s: %s" % (returncode, stderr.strip())
            )
        return getattr(result, "stdout", "") or ""

    def _wait_for_result(self, nonce, since):
        deadline = time.monotonic() + self._result_timeout
        marker = _RESULT_KEY + "|"
        prefix = nonce + "|"
        while True:
            output = self._journal_output(since)
            lines = (
                output.splitlines()
                if isinstance(output, str)
                else list(output or [])
            )
            for line in reversed(lines):
                index = line.find(marker)
                if index < 0:
                    continue
                value = line[index + len(marker):].strip()
                if value.startswith(prefix):
                    return value
            if time.monotonic() >= deadline:
                raise KWinError(
                    "Timed out waiting for KWin activation result"
                )
            time.sleep(self._poll_interval)


class AutoPaste:
    """Deliver transcript text into an armed Target Window."""

    def __init__(
        self,
        kwin=None,
        runner=subprocess.run,
        clear_target_window=None,
        timeout=None,
        env=None,
        user_uid=None,
        user_gid=None,
    ):
        self._runner = runner
        self._timeout = timeout if timeout is not None else config.TYPING_TIMEOUT
        self._env = env or os.environ
        self._uid = user_uid
        self._gid = user_gid
        self._kwin = kwin if kwin is not None else KWinFocusSwapper(
            runner=runner,
            timeout=self._timeout,
            env=self._env,
            user_uid=user_uid,
            user_gid=user_gid,
        )
        self._clear_target_window = clear_target_window or (lambda: None)

    def deliver(self, text, target_window_id):
        """Auto-Paste *text* into *target_window_id*.

        Returns True only when the text was typed cleanly and Return was
        sent.  Never raises: every failure leaves the full transcript in
        the clipboard (the clipboard copy is the caller's responsibility)
        and always restores the previously focused window when it is
        known.

        A Target Window that is gone — already closed at activation time,
        or closed mid-delivery — clears its binding, restores the previous
        focus, and never receives Return.  Logs distinguish "target gone"
        from a failed focus swap and from injection failure.
        """
        text = (text or "").strip()
        if not text:
            return False

        previous = None
        try:
            try:
                activation = self._kwin.activate(target_window_id)
            except Exception as exc:
                logger.warning(
                    "Focus swap failed: activating Target Window %s "
                    "raised: %s — falling back to clipboard-only",
                    target_window_id, exc,
                )
                return False

            if activation is not None:
                previous = activation.previous
                if activation.target_gone:
                    self._clear_armed_binding(target_window_id)
                    return False
                if not activation.activated:
                    logger.warning(
                        "Focus swap failed: could not activate Target "
                        "Window %s — falling back to clipboard-only",
                        target_window_id,
                    )
                    return False

            # Confirm the target is still alive before typing, and again
            # after typing.  If it disappeared mid-delivery, typing may be
            # incomplete (or have gone to another window) — never send
            # Return in that case.
            if not self._require_target_alive(
                target_window_id, "before typing",
            ):
                return False

            if not self._type_text(text):
                logger.warning(
                    "Injection failed: typing into Target Window %s "
                    "failed — not sending Return; falling back to "
                    "clipboard-only",
                    target_window_id,
                )
                return False

            if not self._require_target_alive(
                target_window_id, "after typing",
            ):
                return False

            if not self._send_return():
                self._log_return_failure(target_window_id)
                return False

            return True
        except Exception as exc:
            logger.warning(
                "Auto-Paste to Target Window %s failed: %s — "
                "falling back to clipboard-only",
                target_window_id, exc,
            )
            return False
        finally:
            restore_state = previous
            if restore_state is None:
                # Activation failed before returning a result (timeout,
                # malformed result, unexpected status).  The swapper
                # captured focus independently before moving focus, so
                # restore from that snapshot.
                restore_state = getattr(self._kwin, "previous_focus", None)
            if restore_state is not None:
                self._restore_focus(restore_state)

    # ── internal ──────────────────────────────────────────────────

    def _query_target_alive(self, target_window_id):
        """Ask the KWin swapper whether *target_window_id* still exists.

        Test doubles predating liveness checks may not implement
        ``window_exists``; treat that as "alive" so delivery can proceed.
        """
        exists = getattr(self._kwin, "window_exists", None)
        if exists is None:
            return True
        return bool(exists(target_window_id))

    def _require_target_alive(self, target_window_id, phase):
        """Verify the Target Window is still open, or abort delivery.

        Returns True when delivery may continue.  Returns False when the
        target is gone (clearing the binding, logged as "Target gone") or
        when KWin cannot answer the liveness query (logged as a failed
        focus swap, leaving the binding intact).
        """
        try:
            alive = self._query_target_alive(target_window_id)
        except Exception as exc:
            logger.warning(
                "Focus swap failed: KWin could not verify Target Window "
                "%s %s: %s — falling back to clipboard-only",
                target_window_id, phase, exc,
            )
            return False
        if not alive:
            self._clear_armed_binding(target_window_id, phase)
            return False
        return True

    def _log_return_failure(self, target_window_id):
        """Log why Return failed, distinguishing target loss from injection."""
        try:
            alive = self._query_target_alive(target_window_id)
        except Exception as exc:
            logger.warning(
                "Focus swap failed: KWin could not verify Target Window %s "
                "after Return failure: %s",
                target_window_id, exc,
            )
            logger.warning(
                "Injection failed: sending Return to Target Window %s "
                "failed — falling back to clipboard-only",
                target_window_id,
            )
            return
        if not alive:
            self._clear_armed_binding(target_window_id, "after Return failed")
            return
        logger.warning(
            "Injection failed: sending Return to Target Window %s failed — "
            "falling back to clipboard-only",
            target_window_id,
        )

    def _clear_armed_binding(self, target_window_id, phase=None):
        if phase:
            logger.warning(
                "Target gone (%s): Target Window %s no longer exists — "
                "clearing binding; falling back to clipboard-only",
                phase, target_window_id,
            )
        else:
            logger.warning(
                "Target gone: Target Window %s no longer exists — "
                "clearing binding; falling back to clipboard-only",
                target_window_id,
            )
        try:
            self._clear_target_window()
        except Exception as exc:
            logger.warning(
                "Target gone: could not clear Target Window binding: %s",
                exc,
            )

    def _restore_focus(self, previous):
        try:
            self._kwin.restore(previous)
        except Exception as exc:
            logger.warning(
                "Focus swap failed: could not restore previous focus "
                "(window=%s, desktop=%s): %s",
                previous.window_id, previous.desktop_id, exc,
            )

    def _type_text(self, text):
        return self._run_xdotool(
            ["type", "--delay", "5", text], action="type",
        )

    def _send_return(self):
        return self._run_xdotool(["key", "Return"], action="Return")

    def _run_xdotool(self, args, action):
        cmd = ["xdotool"] + args
        try:
            result = _run_for_user(
                self._runner,
                cmd,
                self._env,
                self._uid,
                self._gid,
                timeout=self._timeout,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "xdotool %s timed out after %ss", action, self._timeout,
            )
            return False
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.strip() if exc.stderr else "none"
            logger.warning(
                "xdotool %s exited %s (stderr: %s)",
                action, exc.returncode, stderr,
            )
            return False
        except Exception as exc:
            logger.warning("xdotool %s failed: %s", action, exc)
            return False

        returncode = getattr(result, "returncode", 0)
        if isinstance(returncode, int) and returncode != 0:
            logger.warning(
                "xdotool %s exited %s", action, returncode,
            )
            return False
        return True


# ── KWin script builders ─────────────────────────────────────────────

_JS_HELPERS = r"""
  function windowId(w) {
    if (!w) { return ""; }
    if (w.internalId !== undefined && w.internalId !== null) {
      return String(w.internalId);
    }
    if (w.uuid !== undefined && w.uuid !== null) {
      return String(w.uuid);
    }
    if (w.windowId !== undefined && w.windowId !== null) {
      return String(w.windowId);
    }
    return "";
  }
  function desktopId(desktop) {
    if (desktop === undefined || desktop === null) { return ""; }
    if (typeof desktop === "object") {
      if (desktop.id !== undefined && desktop.id !== null) {
        return String(desktop.id);
      }
      if (desktop.x11DesktopNumber !== undefined &&
          desktop.x11DesktopNumber !== null) {
        return String(desktop.x11DesktopNumber);
      }
    }
    return String(desktop);
  }
  function findWindow(id) {
    if (!id) { return null; }
    var windows = [];
    if (workspace.stackingOrder) {
      windows = workspace.stackingOrder;
    } else if (workspace.clientList) {
      windows = workspace.clientList();
    }
    for (var i = 0; i < windows.length; i++) {
      if (windowId(windows[i]) === id) { return windows[i]; }
    }
    return null;
  }
  function findDesktop(id) {
    if (!id) { return null; }
    if (workspace.desktops) {
      for (var i = 0; i < workspace.desktops.length; i++) {
        var d = workspace.desktops[i];
        if (desktopId(d) === id) { return d; }
        if (d && d.id !== undefined && String(d.id) === id) { return d; }
        if (d && d.x11DesktopNumber !== undefined &&
            String(d.x11DesktopNumber) === id) { return d; }
      }
    }
    return null;
  }
"""


def build_capture_script(result_key, nonce):
    """Return a KWin script capturing the active window and desktop."""
    key_literal = json.dumps(str(result_key))
    nonce_literal = json.dumps(str(nonce))
    return (
        "(function () {\n"
        + _JS_HELPERS
        + r"""
  var RESULT_KEY = %s;
  var NONCE = %s;
  var prev = workspace.activeWindow;
  var prevWindow = windowId(prev);
  var prevDesktop = desktopId(workspace.currentDesktop);
  print(RESULT_KEY + "|" + NONCE + "|captured|" +
        prevWindow + "|" + prevDesktop);
})();
"""
    ) % (key_literal, nonce_literal)


def build_activate_script(target_window_id, result_key, nonce):
    """Return a KWin script activating the target window."""
    target_literal = json.dumps(str(target_window_id))
    key_literal = json.dumps(str(result_key))
    nonce_literal = json.dumps(str(nonce))
    return (
        "(function () {\n"
        + _JS_HELPERS
        + r"""
  var TARGET_ID = %s;
  var RESULT_KEY = %s;
  var NONCE = %s;
  var target = findWindow(TARGET_ID);
  var status = "target_gone";
  if (target) {
    if (target.minimized) { target.minimized = false; }
    if (!target.onAllDesktops) {
      if (target.desktops && target.desktops.length > 0) {
        var wanted = findDesktop(desktopId(target.desktops[0]));
        if (wanted) { workspace.currentDesktop = wanted; }
      } else if (target.desktop !== undefined && target.desktop !== -1) {
        var legacy = findDesktop(String(target.desktop));
        if (legacy) {
          workspace.currentDesktop = legacy;
        } else if (typeof workspace.currentDesktop !== "object") {
          workspace.currentDesktop = target.desktop;
        }
      }
    }
    workspace.activeWindow = target;
    status = "activated";
  }
  print(RESULT_KEY + "|" + NONCE + "|" + status + "||");
})();
"""
    ) % (target_literal, key_literal, nonce_literal)


def build_restore_script(previous_window_id, previous_desktop_id):
    """Return a KWin script restoring the captured window and desktop."""
    window_literal = json.dumps(str(previous_window_id or ""))
    desktop_literal = json.dumps(str(previous_desktop_id or ""))
    return (
        "(function () {\n"
        + _JS_HELPERS
        + r"""
  var PREV_WINDOW = %s;
  var PREV_DESKTOP = %s;
  var prev = findWindow(PREV_WINDOW);
  if (prev) {
    workspace.activeWindow = prev;
  }
  if (PREV_DESKTOP) {
    var desktop = findDesktop(PREV_DESKTOP);
    if (desktop) {
      workspace.currentDesktop = desktop;
    } else if (typeof workspace.currentDesktop !== "object") {
      var number = parseInt(PREV_DESKTOP, 10);
      if (!isNaN(number)) { workspace.currentDesktop = number; }
    }
  }
})();
"""
    ) % (window_literal, desktop_literal)


def build_window_exists_script(window_id, result_key, nonce):
    """Return a KWin script reporting whether *window_id* still exists."""
    window_literal = json.dumps(str(window_id))
    key_literal = json.dumps(str(result_key))
    nonce_literal = json.dumps(str(nonce))
    return (
        "(function () {\n"
        + _JS_HELPERS
        + r"""
  var WINDOW_ID = %s;
  var RESULT_KEY = %s;
  var NONCE = %s;
  var status = findWindow(WINDOW_ID) ? "exists" : "gone";
  print(RESULT_KEY + "|" + NONCE + "|" + status);
})();
"""
    ) % (window_literal, key_literal, nonce_literal)


def _parse_exists_result(raw, nonce):
    parts = raw.split("|")
    if len(parts) < 2 or parts[0] != nonce:
        raise KWinError("Malformed KWin window-exists result: %r" % raw)
    status = parts[1]
    if status == "exists":
        return True
    if status == "gone":
        return False
    raise KWinError(
        "KWin reported unexpected window-exists status: %r" % status
    )


def _parse_result(raw, nonce):
    parts = raw.split("|")
    if len(parts) < 4 or parts[0] != nonce:
        raise KWinError("Malformed KWin activation result: %r" % raw)
    status = parts[1]
    prev_window = parts[2]
    prev_desktop = "|".join(parts[3:])
    return status, prev_window, prev_desktop
