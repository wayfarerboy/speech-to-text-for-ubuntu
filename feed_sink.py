"""NDJSON sinks for a Continuous Feed Session.

A sink takes feed events and writes them as one JSON object per line.
``StdoutSink`` is the default; ``FileSink`` handles ``--out``.

A sink's ``write`` may raise (a closed pipe, a full disk) — the session
treats that as a dead consumer and stops rather than retrying forever.
"""

import subprocess
import sys

import feed_events


class StreamSink:
    """Write NDJSON events to an already-open text stream."""

    def __init__(self, stream, owns_stream=False):
        self._stream = stream
        self._owns_stream = owns_stream
        self._closed = False

    def write(self, event):
        """Write one event as a single line and flush it immediately."""
        if self._closed:
            raise ValueError("sink is closed")
        _write_line(self._stream, event)
        return True

    def close(self):
        """Stop accepting writes; close the stream only if we opened it."""
        if self._closed:
            return
        self._closed = True
        if self._owns_stream:
            self._stream.close()


class StdoutSink(StreamSink):
    """Write events to stdout (never closes it)."""

    def __init__(self, stream=None):
        super().__init__(stream or sys.stdout, owns_stream=False)


class FileSink(StreamSink):
    """Write events to *path*, overwriting it."""

    def __init__(self, path):
        super().__init__(open(path, "w", encoding="utf-8"), owns_stream=True)
        self.path = path


class ProcessSink:
    """Pipe NDJSON events into another process's stdin.

    ``--stream-to`` takes one shell string — typically the
    ``ssh host 'cat >> …-live.feed'`` command pi prints — so the user can
    paste exactly what pi shows.  The command is started via the shell.

    ``close()`` closes stdin and waits for the process, recording its exit
    status in :attr:`exit_status` so the caller can report a non-zero end.
    """

    def __init__(self, command, process_factory=None):
        self.command = command
        self._factory = process_factory or _default_shell_popen
        self._process = self._factory(command)
        self._stdin = self._process.stdin
        self._closed = False
        self.exit_status = None

    def write(self, event):
        """Write one event to the process's stdin."""
        if self._closed:
            raise ValueError("sink is closed")
        status = self._process.poll()
        if status not in (None, 0):
            # The reader died before we noticed: name it rather than
            # filling a pipe nobody drains.
            self.exit_status = status
            raise BrokenPipeError(
                f"--stream-to command exited {status} before the feed stopped"
            )
        _write_line(self._stdin, event)
        return True

    def close(self):
        """Close stdin and wait for the command, recording its exit status."""
        if self._closed:
            return self.exit_status
        self._closed = True
        try:
            self._stdin.close()
        except Exception:
            pass  # the reader may already be gone
        self.exit_status = self._process.wait()
        return self.exit_status

    @property
    def ok(self):
        """True unless the command ended non-zero."""
        return self.exit_status in (None, 0)


def _write_line(stream, event):
    """Write *event* as one flushed NDJSON line."""
    stream.write(feed_events.encode(event) + "\n")
    stream.flush()


def _default_shell_popen(command):
    """Start *command* through the shell with a writable stdin."""
    return subprocess.Popen(
        command,
        shell=True,
        stdin=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
