"""Tests for the feed-mode CLI (issues #9 and #10)."""

import io
import sys

import pytest

sys.path.insert(0, "scripts")

import feed_events
import stt_feed
from feed_sink import FileSink, StdoutSink


class FakeSession:
    """Stands in for ContinuousFeedSession; never touches the microphone."""

    def __init__(self, sink=None, indicator=None, env=None,
                 failure=None, input_ended=True, emit=None):
        self.sink = sink
        self.indicator = indicator
        self.env = env
        self.failure = failure
        self.input_ended = input_ended
        self.emit = emit
        self.started = False
        self.stop_reasons = []
        self.state = "idle"

    def start(self):
        self.started = True
        self.state = "feeding"
        if self.emit is not None:
            self.sink.write(self.emit)
        return True

    def stop(self, reason="user"):
        self.stop_reasons.append(reason)
        self.state = "stopped"


def _run(args, session_factory, capsys=None):
    return stt_feed.run(args, session_factory=session_factory, install_signals=False)


class TestArgs:
    def test_stdout_by_default(self):
        args = stt_feed.parse_args([])
        assert args.out is None
        assert isinstance(stt_feed.build_sink(args), StdoutSink)

    def test_out_selects_file_sink(self, tmp_path):
        args = stt_feed.parse_args(["--out", str(tmp_path / "f.ndjson")])
        assert isinstance(stt_feed.build_sink(args), FileSink)

    def test_no_indicator_flag(self):
        args = stt_feed.parse_args(["--no-indicator"])
        assert stt_feed.build_indicator(args, {}).__class__.__name__ == "NullIndicator"

    def test_out_and_stream_to_are_mutually_exclusive(self, tmp_path):
        with pytest.raises(SystemExit):
            stt_feed.parse_args([
                "--out", str(tmp_path / "f.ndjson"),
                "--stream-to", "ssh host 'cat >> feed'",
            ])


class TestRun:
    def test_writes_lines_to_out_file(self, tmp_path):
        path = tmp_path / "feed.ndjson"
        args = stt_feed.parse_args(["--out", str(path), "--no-indicator"])

        code = _run(args, lambda **kw: FakeSession(emit=feed_events.line("hi"), **kw))

        assert code == 0
        assert '"type": "line", "text": "hi"' in path.read_text()

    def test_stops_with_input_ended_reason(self):
        args = stt_feed.parse_args(["--no-indicator"])
        sessions = []

        def factory(**kwargs):
            session = FakeSession(**kwargs)
            sessions.append(session)
            return session

        assert _run(args, factory) == 0
        assert sessions[0].started is True
        assert sessions[0].stop_reasons == ["input-ended"]

    def test_failure_exits_nonzero_and_stops_with_error(self, capsys):
        args = stt_feed.parse_args(["--no-indicator"])
        sessions = []

        def factory(**kwargs):
            session = FakeSession(
                failure="ConnectionError: socket closed",
                input_ended=False,
                **kwargs,
            )
            sessions.append(session)
            return session

        assert _run(args, factory) == 1
        assert sessions[0].stop_reasons == ["error"]

    def test_indicator_hidden_via_session_stop(self):
        """The CLI never touches the indicator directly — the session owns it."""
        args = stt_feed.parse_args([])
        seen = {}

        def factory(**kwargs):
            seen.update(kwargs)
            return FakeSession(**kwargs)

        _run(args, factory)
        assert seen["indicator"] is not None
        assert seen["sink"] is not None


# ── --stream-to (issue #10) ────────────────────────────────────────────

class FakeProcess:
    def __init__(self, stdin, exit_status=0):
        self.stdin = stdin
        self.exit_status = exit_status

    def poll(self):
        return None  # still running

    def wait(self):
        return self.exit_status


class RecordingStdin(io.StringIO):
    """Keeps its contents readable after close (the sink closes stdin)."""

    def close(self):
        self._captured = self.getvalue()
        super().close()

    def value(self):
        if hasattr(self, "_captured"):
            return self._captured
        return self.getvalue()


def _stdin_factory(capture, exit_status=0):
    """Process factory that records stdin writes and exits 0."""

    def factory(_command):
        capture["stdin"] = RecordingStdin()
        capture["process"] = FakeProcess(capture["stdin"], exit_status)
        return capture["process"]

    return factory


class TestStartFailure:
    def test_session_that_fails_to_start_exits_nonzero(self, caplog):
        """arecord missing must not produce a traceback and exit 0."""
        args = stt_feed.parse_args(["--no-indicator", "--out", "/tmp/x.ndjson"])

        class DeadSession(FakeSession):
            def start(self):
                self.state = "stopped"
                return False

        import logging

        with caplog.at_level(logging.ERROR):
            code = stt_feed.run(
                args,
                session_factory=lambda **kw: DeadSession(
                    failure="FileNotFoundError: arecord", input_ended=False, **kw
                ),
                install_signals=False,
            )

        assert code == 1
        assert any("FileNotFoundError" in r.message for r in caplog.records)


class TestStreamTo:
    def test_one_pasted_shell_string_is_passed_verbatim(self):
        command = "ssh pi@host 'cat >> /tmp/topic-live.feed'"
        args = stt_feed.parse_args(["--stream-to", command])
        capture = {}
        sink = stt_feed.build_sink(
            args, process_factory=_stdin_factory(capture),
        )
        assert sink.command == command
        assert capture["process"] is not None

    def test_events_reach_the_command_stdin(self):
        capture = {}
        args = stt_feed.parse_args(["--stream-to", "cat", "--no-indicator"])

        code = stt_feed.run(
            args,
            session_factory=lambda **kw: FakeSession(
                emit=feed_events.line("spoken"), **kw
            ),
            install_signals=False,
            process_factory=_stdin_factory(capture),
        )

        assert code == 0
        assert '"type": "line", "text": "spoken"' in capture["stdin"].value()

    def test_start_failure_is_named_and_exits_nonzero(self, caplog):
        def boom(_command):
            raise OSError("cannot start shell")

        args = stt_feed.parse_args(["--stream-to", "ssh host", "--no-indicator"])

        import logging

        with caplog.at_level(logging.ERROR):
            code = stt_feed.run(
                args,
                session_factory=lambda **kw: FakeSession(**kw),
                install_signals=False,
                process_factory=boom,
            )

        assert code == 1
        assert any("OSError" in r.message for r in caplog.records)

    def test_nonzero_command_exit_makes_run_fail(self, caplog):
        capture = {}
        args = stt_feed.parse_args(["--stream-to", "cat", "--no-indicator"])

        import logging

        with caplog.at_level(logging.ERROR):
            code = stt_feed.run(
                args,
                session_factory=lambda **kw: FakeSession(**kw),
                install_signals=False,
                process_factory=_stdin_factory(capture, exit_status=2),
            )

        assert code == 1
        assert any("exited 2" in r.message for r in caplog.records)
