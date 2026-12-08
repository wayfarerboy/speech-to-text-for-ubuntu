"""Tests for feed NDJSON sinks (issue #9)."""

import io
from unittest import mock

import pytest

import feed_events
from feed_sink import FileSink, ProcessSink, StdoutSink


class TestStdoutSink:
    def test_writes_one_json_object_per_line(self):
        stream = io.StringIO()
        sink = StdoutSink(stream)

        sink.write(feed_events.line("hello there"))
        sink.write(feed_events.ping())

        assert stream.getvalue() == (
            '{"type": "line", "text": "hello there"}\n'
            '{"type": "ping"}\n'
        )

    def test_flushes_each_write(self):
        """A reader must never wait for a buffer to fill."""

        class RecordingStream(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flushes = 0

            def flush(self):
                self.flushes += 1
                super().flush()

        stream = RecordingStream()
        sink = StdoutSink(stream)
        sink.write(feed_events.ping())
        assert stream.flushes == 1

    def test_close_leaves_stream_open(self):
        stream = io.StringIO()
        StdoutSink(stream).close()
        assert not stream.closed

    def test_write_after_close_raises(self):
        sink = StdoutSink(io.StringIO())
        sink.close()
        with pytest.raises(ValueError, match="closed"):
            sink.write(feed_events.ping())


class TestFileSink:
    def test_writes_events_to_path(self, tmp_path):
        path = tmp_path / "feed.ndjson"
        sink = FileSink(str(path))
        sink.write(feed_events.line("hi"))
        sink.write(feed_events.bye("user"))
        sink.close()

        assert path.read_text() == (
            '{"type": "line", "text": "hi"}\n'
            '{"type": "bye", "reason": "user"}\n'
        )

    def test_close_closes_the_file(self, tmp_path):
        sink = FileSink(str(tmp_path / "feed.ndjson"))
        sink.close()
        assert sink._stream.closed


# ── ProcessSink (issue #10) ────────────────────────────────────────────

class FakeProcess:
    """Stands in for subprocess.Popen with a writable stdin."""

    def __init__(self, stdin, exit_status=0):
        self.stdin = stdin
        self.exit_status = exit_status
        self.waited = False

    def poll(self):
        return None  # still running

    def wait(self):
        self.waited = True
        return self.exit_status


class TestProcessSink:
    def test_starts_command_via_the_shell(self, monkeypatch):
        """One pasted shell string → the shell, stdin piped."""
        import subprocess

        popen = mock.MagicMock()
        popen.return_value = FakeProcess(io.StringIO(), 0)
        monkeypatch.setattr(subprocess, "Popen", popen)

        command = "ssh pi@host 'cat >> /tmp/topic-live.feed'"
        ProcessSink(command)

        popen.assert_called_once()
        assert popen.call_args[0][0] == command
        kwargs = popen.call_args[1]
        assert kwargs["shell"] is True
        assert kwargs["stdin"] == subprocess.PIPE
        assert kwargs["text"] is True

    def test_events_reach_stdin_as_ndjson(self):
        stdin = io.StringIO()
        sink = ProcessSink(
            "cat", process_factory=lambda cmd: FakeProcess(stdin, 0),
        )
        sink.write(feed_events.line("spoken words"))
        sink.write(feed_events.bye("user"))

        assert stdin.getvalue() == (
            '{"type": "line", "text": "spoken words"}\n'
            '{"type": "bye", "reason": "user"}\n'
        )

    def test_close_closes_stdin_and_records_exit_status(self):
        stdin = io.StringIO()
        process = FakeProcess(stdin, 0)
        sink = ProcessSink("cat", process_factory=lambda cmd: process)

        sink.write(feed_events.ping())
        status = sink.close()

        assert stdin.closed is True
        assert process.waited is True
        assert status == 0
        assert sink.ok is True

    def test_nonzero_exit_is_not_ok(self):
        sink = ProcessSink(
            "false", process_factory=lambda cmd: FakeProcess(io.StringIO(), 3),
        )
        sink.close()
        assert sink.exit_status == 3
        assert sink.ok is False

    def test_write_after_close_raises(self):
        sink = ProcessSink(
            "cat", process_factory=lambda cmd: FakeProcess(io.StringIO(), 0),
        )
        sink.close()
        with pytest.raises(ValueError, match="closed"):
            sink.write(feed_events.ping())

    def test_unstartable_command_raises(self):
        def boom(_command):
            raise OSError("no shell here")

        with pytest.raises(OSError, match="no shell"):
            ProcessSink("ssh host", process_factory=boom)

    def test_broken_pipe_propagates_once(self):
        """A dead reader surfaces as BrokenPipeError, not an endless retry."""

        class DeadStdin(io.StringIO):
            def write(self, _data):
                raise BrokenPipeError("reader gone")

        sink = ProcessSink(
            "cat", process_factory=lambda cmd: FakeProcess(DeadStdin(), 0),
        )
        with pytest.raises(BrokenPipeError):
            sink.write(feed_events.line("hi"))

    def test_write_names_a_reader_that_died_mid_session(self):
        """A dead downstream process is named immediately, not after buffering."""

        class DeadProcess(FakeProcess):
            def poll(self):
                return 7

        sink = ProcessSink(
            "ssh host 'cat >> feed'",
            process_factory=lambda cmd: DeadProcess(io.StringIO(), 0),
        )

        with pytest.raises(BrokenPipeError, match="exited 7"):
            sink.write(feed_events.line("nobody is listening"))

        assert sink.exit_status == 7
        assert sink.ok is False
