"""ContinuousFeedSession — one long-running Deepgram stream, emitted as NDJSON.

Feed mode is the counterpart of push-to-talk.  Nothing is typed and nothing
reaches the clipboard: every final segment becomes a ``line`` event on a
sink (stdout, a file, or a downstream process), a ``ping`` heartbeat is
emitted after a silent spell, and stopping writes a final ``bye``.

The microphone is captured by ``arecord`` writing raw PCM into a FIFO; a
worker thread reads the FIFO and feeds Deepgram.  The indicator stays
visible for the whole session.

Failures are recorded in :attr:`ContinuousFeedSession.failure` by exception
name so the CLI can report them and exit non-zero instead of producing a
silently empty feed.  A start-up failure (no ``arecord``, bad permissions, a
busy device) tears the session back down to ``stopped``: the FIFO is removed,
no ``bye`` is written, and both session threads are joined so nothing is left
running.
"""

import logging
import os
import subprocess
import threading
import time

import feed_events

logger = logging.getLogger(__name__)

ARECORD_ARGS = [
    "arecord",
    "-f", "S16_LE",
    "-r", "16000",
    "-c", "1",
    "--file-type", "raw",
]

DEFAULT_HEARTBEAT_INTERVAL = 5.0  # seconds of silence before a ping

# The FIFO is opened non-blocking and read in short polls, so a reader parked
# before a writer ever attached (a failed start) can still observe the stop
# event instead of blocking forever inside open()/read().
FIFO_POLL_INTERVAL = 0.05  # seconds between FIFO reads while idle


class ContinuousFeedSession:
    """A Continuous Feed Session: start, emit events, stop.

    Args:
        sink: object with ``write(event)`` and ``close()``.
        indicator: object with ``show("recording")`` and ``hide()``.
        env: environment for the ``arecord`` subprocess.
        deepgram_factory: ``factory(on_segment=…) -> client``; defaults to
            :class:`DeepgramStreamingClient`.
        clock: monotonic time source, injectable for heartbeat tests.
        heartbeat_interval: seconds of silence before a ``ping``.
        fifo_path: override the FIFO path (defaults to a per-pid path).
    """

    def __init__(self, sink, indicator, env,
                 deepgram_factory=None,
                 clock=time.monotonic,
                 heartbeat_interval=DEFAULT_HEARTBEAT_INTERVAL,
                 fifo_path=None):
        self._sink = sink
        self._indicator = indicator
        self._env = env
        self._dg_factory = deepgram_factory or _build_default_dg_client
        self._clock = clock
        self._heartbeat_interval = heartbeat_interval
        self._fifo_path = fifo_path

        self._state = "idle"
        self._failure = None
        self._sink_failed = False
        self._stopping = False
        self._recording_process = None
        self._stream_thread = None
        self._heartbeat_thread = None
        self._stop_event = None
        self._last_event_at = None
        self._input_ended = False
        self._aborted = False

    # ── public API ─────────────────────────────────────────────────

    @property
    def state(self):
        """``idle`` → ``feeding`` → ``stopped``."""
        return self._state

    @property
    def failure(self):
        """``"<ExceptionName>: <message>"`` if the feed failed, else None."""
        return self._failure

    @property
    def input_ended(self):
        """True once the audio input closed on its own (e.g. arecord exited)."""
        return self._input_ended

    def start(self):
        """Begin the feed.  Returns ``False`` if already running."""
        if self._state != "idle":
            return False

        if self._fifo_path is None:
            self._fifo_path = f"/tmp/stt_feed_{os.getpid()}.fifo"
        if os.path.exists(self._fifo_path):
            try:
                os.unlink(self._fifo_path)
            except OSError:
                pass

        self._state = "feeding"
        self._last_event_at = self._clock()
        self._stop_event = threading.Event()

        self._indicator.show("recording")

        try:
            os.mkfifo(self._fifo_path)
        except FileExistsError:
            os.unlink(self._fifo_path)
            os.mkfifo(self._fifo_path)

        self._stream_thread = threading.Thread(
            target=self._stream_thread_main, daemon=True,
        )
        self._stream_thread.start()

        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True,
        )
        self._heartbeat_thread.start()

        try:
            self._recording_process = subprocess.Popen(
                ARECORD_ARGS + [self._fifo_path],
                env=self._env,
            )
        except Exception as exc:
            self._abort_start(exc)
            return False

        logger.info("Feed session started (fifo=%s)", self._fifo_path)
        return True

    def _abort_start(self, exc):
        """Start-up failure: name it, show nothing, leave nothing running.

        Nothing was ever fed, so no ``bye`` is written and the sink is left
        for the CLI to close.  The stop event releases the reader parked in
        its (non-blocking, polling) FIFO open, and both session threads are
        joined so no thread survives a failed start.
        """
        self._failure = self._describe(exc)
        logger.error("Feed failed to start: %s", self._failure)
        self._sink_failed = True  # nothing was ever emitted
        self._aborted = True
        if self._stop_event is not None:
            self._stop_event.set()
        self._join_stream_thread()
        self._join_heartbeat_thread()
        self._remove_fifo()
        self._indicator.hide()
        self._state = "stopped"

    def stop(self, reason=feed_events.REASON_USER):
        """End the feed: drain the stream, write ``bye``, clean up.

        Idempotent, and safe to call from the worker thread.
        """
        if self._state in ("idle", "stopped") or self._stopping:
            return
        self._stopping = True
        self._state = "stopping"
        logger.info("Feed session stopping (reason=%s)", reason)

        if self._stop_event is not None:
            self._stop_event.set()

        # Stop the heartbeat before the goodbye: a ping landing after bye,
        # or on the already-closed sink, would fail a clean stop.
        self._join_heartbeat_thread()
        self._terminate_arecord()
        self._join_stream_thread()

        # Every segment that arrived during the drain has been emitted by
        # now, so the goodbye is genuinely the last event on the wire.
        self._write(feed_events.bye(reason))

        self._indicator.hide()
        self._remove_fifo()
        try:
            self._sink.close()
        except Exception as exc:
            logger.warning("Closing feed sink failed: %s", exc)

        self._state = "stopped"
        self._stopping = False

    def maybe_heartbeat(self):
        """Emit a ``ping`` if the feed has been silent long enough."""
        if self._state != "feeding" or self._last_event_at is None:
            return
        if self._clock() - self._last_event_at >= self._heartbeat_interval:
            self._write(feed_events.ping())

    # ── sink plumbing ─────────────────────────────────────────────

    def _write(self, event):
        """Write *event* to the sink; a dead sink ends the session, once."""
        if self._sink_failed:
            return False
        try:
            self._sink.write(event)
        except Exception as exc:
            self._fail(exc)
            return False
        self._last_event_at = self._clock()
        return True

    @staticmethod
    def _describe(exc):
        """Name an exception the way the wire and the logs want it."""
        return f"{type(exc).__name__}: {exc}"

    def _fail(self, exc):
        """Record a failure by name, stop emitting, and stop the session."""
        message = self._describe(exc)
        if self._failure is None:
            self._failure = message
            logger.error("Feed failed: %s", message)
        # A broken downstream reader would raise again on the goodbye.
        self._sink_failed = True
        self.stop(feed_events.REASON_ERROR)

    # ── segments ──────────────────────────────────────────────────

    def _on_segment(self, text):
        """Deepgram handler: one final segment → one ``line`` event."""
        text = (text or "").strip()
        if not text:
            return
        self._write(feed_events.line(text))

    # ── worker thread ─────────────────────────────────────────────

    def _stream_thread_main(self):
        """Connect Deepgram, read the FIFO, feed audio, drain on stop."""
        if self._aborted:
            return

        try:
            dg = self._dg_factory(on_segment=self._on_segment)
        except Exception as exc:
            self._fail(exc)
            return

        try:
            _run_async(dg.connect())
            logger.info("Deepgram connected (feed mode)")
        except Exception as exc:
            self._fail(exc)
            return

        # A failed start may have aborted while we were connecting.
        if self._aborted:
            return

        try:
            self._feed_fifo(dg)
        except Exception as exc:
            self._fail(exc)
            return

        # A failed start never fed anything: skip the drain too.
        if self._aborted:
            return

        # Drain remaining finals; each one is emitted via _on_segment.
        try:
            _run_async(dg.stop_and_get_text())
        except Exception as exc:
            logger.warning("Deepgram drain failed: %s", exc)

    def _open_fifo(self):
        """Open the FIFO for reading without ever parking forever.

        A bare blocking ``open()`` on a FIFO waits until a writer appears,
        which is uncancellable: a failed start (no ``arecord``) would leave
        this reader stuck inside the open for good.  Opening non-blocking
        returns at once even with no writer, so the caller can poll for data
        while honouring the stop event.
        """
        try:
            return open(self._fifo_path, "rb", buffering=0,
                        opener=self._nonblocking_opener)
        except OSError as exc:
            if not self._stop_event.is_set():
                logger.warning("Opening feed FIFO failed: %s", exc)
            return None

    @staticmethod
    def _nonblocking_opener(path, flags):
        return os.open(path, flags | os.O_NONBLOCK)

    def _feed_fifo(self, dg):
        """Read FIFO chunks and feed them to Deepgram until stopped."""
        if self._aborted:
            return
        fifo = self._open_fifo()
        if fifo is None:
            return
        started = False
        with fifo:
            while True:
                if self._aborted:
                    break
                try:
                    chunk = fifo.read(8192)
                except BlockingIOError:
                    chunk = None

                if chunk:
                    started = True
                    try:
                        _run_async(dg.feed_audio_async(chunk))
                    except Exception as exc:
                        self._fail(exc)
                        return
                    continue

                if chunk == b"":
                    # FIFO read EOF: no writer is attached (or none is left).
                    if started:
                        # The writer closed under us: the input ended.
                        if not self._stop_event.is_set():
                            self._input_ended = True
                            logger.info("Audio input ended — feed should stop")
                        break
                    if self._stop_event.is_set() or self._aborted:
                        # Starting failed, or we are stopping before any audio
                        # arrived: nothing left to drain.
                        break
                    if self._recorder_exited():
                        # arecord came up and exited without opening the FIFO
                        # (e.g. a busy device): the input never started.
                        self._input_ended = True
                        logger.info("Audio input ended — feed should stop")
                        break
                    # No writer has opened the FIFO yet (arecord is still
                    # starting): wait for the stop event rather than park in a
                    # blocking open forever.
                    self._stop_event.wait(FIFO_POLL_INTERVAL)
                    continue

                # Writer attached but no audio queued yet: wait briefly,
                # staying responsive to the stop event.  While stopping keep
                # reading until the recorder closes, so the tail is drained.
                self._stop_event.wait(FIFO_POLL_INTERVAL)

    def _heartbeat_loop(self):
        """Ping on silence for as long as the session is feeding."""
        while not self._stop_event.wait(0.25):
            try:
                self.maybe_heartbeat()
            except Exception as exc:
                logger.warning("Heartbeat failed: %s", exc)
                return

    # ── cleanup ───────────────────────────────────────────────────

    def _recorder_exited(self):
        """True once the ``arecord`` process has exited on its own."""
        proc = self._recording_process
        return proc is not None and proc.poll() is not None

    def _terminate_arecord(self):
        proc = self._recording_process
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning("arecord did not exit after SIGTERM — sending SIGKILL")
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        self._recording_process = None

    def _join_heartbeat_thread(self):
        thread = self._heartbeat_thread
        if thread is None:
            return
        if thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=2)
        self._heartbeat_thread = None

    def _join_stream_thread(self):
        thread = self._stream_thread
        if thread is None:
            return
        # Never join ourselves: stop() can be triggered from the worker.
        if thread is threading.current_thread():
            self._stream_thread = None
            return
        if thread.is_alive():
            thread.join(timeout=15)
            if thread.is_alive():
                logger.warning("Feed stream thread did not stop after 15s")
        self._stream_thread = None

    def _remove_fifo(self):
        if self._fifo_path and os.path.exists(self._fifo_path):
            try:
                os.unlink(self._fifo_path)
            except OSError:
                pass


# ── helpers ──────────────────────────────────────────────────────────

_EVENT_LOOP = None
_EVENT_LOOP_LOCK = threading.Lock()


def _get_loop():
    """Return a persistent event loop (lazy-init, thread-safe)."""
    global _EVENT_LOOP
    with _EVENT_LOOP_LOCK:
        if _EVENT_LOOP is None:
            import asyncio

            _EVENT_LOOP = asyncio.new_event_loop()
            threading.Thread(target=_EVENT_LOOP.run_forever, daemon=True).start()
    return _EVENT_LOOP


def _run_async(coro):
    """Run async coroutine synchronously on the shared event loop."""
    import asyncio

    future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    return future.result()


def _build_default_dg_client(**kwargs):
    from deepgram_streaming_client import DeepgramStreamingClient

    return DeepgramStreamingClient(**kwargs)
