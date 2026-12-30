"""Tests for the Continuous Feed Session (issue #9).

Feed mode emits NDJSON transcript events instead of typing them:

    {"type":"line","text":"…"}  {"type":"ping"}  {"type":"bye","reason":"…"}
"""

import ast
import inspect
import os
import subprocess
import threading
from unittest import mock

import pytest

import continuous_feed_session as cfs_module
import feed_events
from continuous_feed_session import ContinuousFeedSession
from tests.fake_adapters import FakeIndicator


# ── fakes ──────────────────────────────────────────────────────────────

class FakeSink:
    """Records events in write order; tracks close."""

    def __init__(self, fail_on_write=None):
        self.events = []
        self.closed = False
        self.fail_on_write = fail_on_write  # 1-based index that raises

    def write(self, event):
        if self.fail_on_write and len(self.events) + 1 == self.fail_on_write:
            raise BrokenPipeError("reader gone")
        self.events.append(event)
        return True

    def close(self):
        self.closed = True

    def types(self):
        return [e["type"] for e in self.events]


class FakeDeepgramClient:
    """Fake streaming client; the session installs its own on_segment."""

    def __init__(self, on_segment=None, connect_raises=None,
                 feed_raises=None, stop_text=""):
        self.on_segment = on_segment
        self.connect_raises = connect_raises
        self.feed_raises = feed_raises
        self.stop_text = stop_text
        self.connected = False
        self.stopped = False
        self.fed_chunks = []

    async def connect(self):
        if self.connect_raises:
            raise self.connect_raises
        self.connected = True

    async def feed_audio_async(self, chunk):
        if self.feed_raises:
            raise self.feed_raises
        self.fed_chunks.append(chunk)

    async def stop_and_get_text(self):
        self.stopped = True
        return self.stop_text

    # test helper: simulate a segment arriving from Deepgram
    def emit(self, text):
        self.on_segment(text)


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


# ── fixture helpers ────────────────────────────────────────────────────

def _fake_popen():
    proc = mock.MagicMock(spec=subprocess.Popen)
    proc.pid = 4242
    return proc


@pytest.fixture
def patched_io(monkeypatch):
    """Stop the session touching real FIFOs, arecord, or threads."""
    # Start the shared asyncio loop BEFORE threading.Thread is mocked,
    # otherwise the loop's own runner thread never runs and _run_async hangs.
    cfs_module._get_loop()

    monkeypatch.setattr(os, "mkfifo", mock.MagicMock())
    monkeypatch.setattr(subprocess, "Popen",
                        mock.MagicMock(return_value=_fake_popen()))
    monkeypatch.setattr(threading, "Thread", mock.MagicMock())
    monkeypatch.setattr(threading, "Event", mock.MagicMock())


def _session(**overrides):
    kwargs = dict(
        sink=FakeSink(),
        indicator=FakeIndicator(),
        env={"HOME": "/tmp"},
        deepgram_factory=lambda **kw: FakeDeepgramClient(**kw),
        clock=FakeClock(),
        heartbeat_interval=5.0,
        fifo_path="/tmp/stt_feed_test.fifo",
    )
    kwargs.update(overrides)
    return ContinuousFeedSession(**kwargs)


# ── lifecycle ──────────────────────────────────────────────────────────

class TestLifecycle:
    def test_start_shows_indicator_and_enters_feeding(self, patched_io):
        session = _session()
        assert session.state == "idle"

        assert session.start() is True
        assert session.state == "feeding"
        assert ("show", "recording") in session._indicator.calls

    def test_double_start_blocked(self, patched_io):
        session = _session()
        session.start()
        assert session.start() is False
        assert session.state == "feeding"

    def test_stop_without_start_is_safe(self, patched_io):
        session = _session()
        session.stop("user")
        assert session.state == "idle"
        assert session._sink.events == []


# ── line events ────────────────────────────────────────────────────────

class TestLineEvents:
    def test_final_segment_written_as_line_event(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session._on_segment("hello world")

        assert sink.events == [{"type": "line", "text": "hello world"}]

    def test_segments_written_immediately_not_batched(self, patched_io):
        """Each segment is one event, emitted as it arrives — before stop()."""
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session._on_segment("first")
        assert sink.events == [{"type": "line", "text": "first"}]

        session._on_segment("second")
        assert [e["text"] for e in sink.events] == ["first", "second"]

    def test_empty_segment_ignored(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session._on_segment("   ")

        assert sink.events == []


# ── heartbeat ──────────────────────────────────────────────────────────

class TestHeartbeat:
    def test_ping_after_heartbeat_interval_of_silence(self, patched_io):
        clock = FakeClock()
        sink = FakeSink()
        session = _session(sink=sink, clock=clock)
        session.start()

        session.maybe_heartbeat()
        assert sink.events == []          # not yet

        clock.advance(5.0)
        session.maybe_heartbeat()
        assert sink.events == [{"type": "ping"}]

    def test_no_ping_while_lines_flow(self, patched_io):
        clock = FakeClock()
        sink = FakeSink()
        session = _session(sink=sink, clock=clock)
        session.start()

        clock.advance(4.0)
        session._on_segment("still talking")
        clock.advance(4.0)               # 4s since the line, not 5
        session.maybe_heartbeat()

        assert sink.types() == ["line"]

    def test_ping_repeats_on_continued_silence(self, patched_io):
        clock = FakeClock()
        sink = FakeSink()
        session = _session(sink=sink, clock=clock)
        session.start()

        clock.advance(5.0)
        session.maybe_heartbeat()
        clock.advance(5.0)
        session.maybe_heartbeat()

        assert sink.types() == ["ping", "ping"]


# ── stop ───────────────────────────────────────────────────────────────

class TestStop:
    def test_line_events_precede_bye(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session._on_segment("a line")
        session.stop("user")

        assert sink.types() == ["line", "bye"]
        assert sink.events[-1]["reason"] == "user"

    def test_stop_hides_indicator_and_closes_sink(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session.stop("user")

        assert ("hide",) in session._indicator.calls
        assert sink.closed is True
        assert session.state == "stopped"

    def test_stop_is_idempotent(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()

        session.stop("user")
        session.stop("again")

        assert sink.types() == ["bye"]

    def test_fifo_removed_on_stop(self, patched_io, tmp_path, monkeypatch):
        fifo = tmp_path / "feed.fifo"
        fifo.write_bytes(b"")
        session = _session(fifo_path=str(fifo))
        session.start()

        session.stop("user")

        assert not fifo.exists()


# ── failures ───────────────────────────────────────────────────────────

class TestFailures:
    def test_deepgram_connect_failure_is_named(self, patched_io):
        """Failures are recorded by exception name, not swallowed."""
        session = _session(
            deepgram_factory=lambda **kw: FakeDeepgramClient(
                connect_raises=ConnectionError("socket closed"),
                **kw,
            ),
        )
        session.start()

        # The worker runs on a thread; drive it inline instead.
        session._stream_thread_main()

        assert session.failure is not None
        assert "ConnectionError" in session.failure

    def test_stop_after_failure_reports_bye_with_error_reason(self, patched_io):
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()
        session._failure = "ConnectionError: socket closed"

        session.stop("error")

        assert sink.events[-1]["type"] == "bye"
        assert sink.events[-1]["reason"] == "error"

    def test_broken_sink_stops_the_session(self, patched_io):
        """A dead consumer is reported once, not retried forever."""
        sink = FakeSink(fail_on_write=1)
        session = _session(sink=sink)
        session.start()

        session._on_segment("nobody is reading")

        assert session.failure is not None
        assert "BrokenPipeError" in session.failure
        assert session.state == "stopped"


# ── input ending ───────────────────────────────────────────────────────

class TestInputEnded:
    def test_input_ended_when_fifo_closes(self, patched_io, monkeypatch):
        """A closed FIFO marks the input as ended so the CLI can stop."""
        session = _session()
        session.start()
        session._stop_event.is_set.return_value = False

        class FakeFifo:
            def __init__(self):
                self.chunks = [b"pcm"]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, _n):
                return self.chunks.pop(0) if self.chunks else b""

        monkeypatch.setattr("builtins.open", lambda *a, **k: FakeFifo())

        class FakeDG:
            async def feed_audio_async(self, chunk):
                pass

        session._feed_fifo(FakeDG())

        assert session.input_ended is True

    def test_input_ended_false_while_feeding(self, patched_io):
        session = _session()
        assert session.input_ended is False


# ── feed mode never types ──────────────────────────────────────────────

class TestStopRace:
    def test_no_ping_after_bye(self, patched_io):
        """A heartbeat must never land after the goodbye."""
        clock = FakeClock()
        sink = FakeSink()
        session = _session(sink=sink, clock=clock)
        session.start()

        session.stop("user")
        clock.advance(60.0)
        session.maybe_heartbeat()

        assert sink.types() == ["bye"]

    def test_stop_joins_heartbeat_thread(self, patched_io, monkeypatch):
        """Stop waits for the heartbeat thread so it cannot write later."""
        joined = []

        class RecordingThread:
            def __init__(self, *a, **kw):
                pass

            def start(self):
                pass

            def is_alive(self):
                return True

            def join(self, timeout=None):
                joined.append(timeout)

        monkeypatch.setattr(threading, "Thread", RecordingThread)

        session = _session()
        session.start()
        session.stop("user")

        assert joined, "stop did not join the heartbeat thread"


class TestStartFailure:
    def test_arecord_failure_is_named_and_start_returns_false(self, patched_io):
        session = _session()
        with mock.patch.object(
            subprocess, "Popen", side_effect=FileNotFoundError("arecord"),
        ):
            started = session.start()

        assert started is False
        assert session.failure is not None
        assert "FileNotFoundError" in session.failure
        assert session.state == "stopped"
        assert ("hide",) in session._indicator.calls

    def test_failed_start_leaves_no_session_threads_alive(
        self, tmp_path, monkeypatch,
    ):
        """A failed start must release the parked reader and join both threads.

        Uses real threads (no ``patched_io``) so a reader left inside the
        FIFO open would still be alive when ``start()`` returns.
        """
        # The shared asyncio loop is not a session thread: start it first.
        cfs_module._get_loop()
        before = set(threading.enumerate())

        fifo = tmp_path / "feed.fifo"
        session = _session(fifo_path=str(fifo))

        opened = threading.Event()
        original_open = session._open_fifo

        def open_spy():
            handle = original_open()
            opened.set()
            return handle

        monkeypatch.setattr(session, "_open_fifo", open_spy)

        def failing_popen(*_args, **_kwargs):
            # Let the reader reach the FIFO before the recorder fails, so the
            # release-the-parked-reader path is genuinely exercised.
            assert opened.wait(5), "reader never reached the FIFO"
            raise FileNotFoundError("arecord")

        monkeypatch.setattr(subprocess, "Popen", failing_popen)

        assert session.start() is False

        # The failure is still named and nothing was shown or emitted.
        assert session.failure is not None
        assert "FileNotFoundError" in session.failure
        assert session.state == "stopped"
        assert ("hide",) in session._indicator.calls
        assert session._sink.events == []          # no bye: nothing was fed
        assert not fifo.exists()

        # Both session threads were joined, and none survive the failed start.
        assert session._stream_thread is None
        assert session._heartbeat_thread is None
        survivors = [
            thread for thread in threading.enumerate()
            if thread not in before
            and thread is not threading.current_thread()
            and thread.is_alive()
        ]
        assert survivors == [], f"session threads survived: {survivors}"


class TestNoTyping:
    def test_module_has_no_typing_dependencies(self):
        """Feed mode must never type or touch the clipboard.

        Checked via the AST (imports, names, attributes) rather than raw
        source, so prose in the module docstring can discuss typing.
        """
        tree = ast.parse(inspect.getsource(cfs_module))
        symbols = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                symbols.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                symbols.add(node.module.split(".")[0])
            elif isinstance(node, (ast.Name, ast.Attribute)):
                symbols.add(getattr(node, "id", None) or node.attr)

        lowered = {s.lower() for s in symbols}
        for forbidden in (
            "text_typer", "texttyper", "xdotool", "wtype", "xclip",
            "transcript_delivery", "transcriptdelivery",
        ):
            assert forbidden not in lowered
        assert not any("clipboard" in s for s in lowered)

    def test_session_has_no_typer(self, patched_io):
        session = _session()
        assert not hasattr(session, "_typer")

    def test_feed_delivery_never_uses_shared_push_to_talk_seam(self, patched_io):
        """Continuous Feed Sessions remain unaffected by the delivery seam."""
        sink = FakeSink()
        session = _session(sink=sink)
        session.start()
        session.stop("user")

        assert sink.types() == ["bye"]
        assert not hasattr(session, "_delivery")


# ── event vocabulary ───────────────────────────────────────────────────

class TestEventVocabulary:
    def test_event_shapes(self):
        assert feed_events.line("hi") == {"type": "line", "text": "hi"}
        assert feed_events.ping() == {"type": "ping"}
        assert feed_events.bye("user") == {"type": "bye", "reason": "user"}

    def test_encode_is_one_json_object_per_line(self):
        encoded = feed_events.encode(feed_events.line("hi there"))
        assert "\n" not in encoded
        assert encoded == '{"type": "line", "text": "hi there"}'
