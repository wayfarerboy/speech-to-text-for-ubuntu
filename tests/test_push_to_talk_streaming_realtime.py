"""End-to-end push-to-talk streaming tests against a real FIFO + thread
(issue #11).

Unlike ``tests/test_push_to_talk_session_streaming.py`` (which mocks
``threading.Thread`` to keep the unit tests synchronous), these tests let
the real background thread run against a real FIFO, so they prove the
actual capture-to-feed path: each chunk written by the "recorder" reaches
Deepgram as it is captured, not after a buffer fills.
"""

import os
import subprocess
import threading
import time
from unittest import mock

from push_to_talk_session_streaming import PushToTalkSessionStreaming
from tests.fake_adapters import FakeIndicator, FakeTranscriber, FakeTyper


class FakeDeepgramClient:
    """Records fed chunks (and when each arrived) for timing assertions."""

    def __init__(self):
        self.fed_chunks = []
        self.fed_at = []
        self.connected = False
        self.stopped = False

    async def connect(self):
        self.connected = True

    async def feed_audio_async(self, chunk):
        self.fed_chunks.append(chunk)
        self.fed_at.append(time.monotonic())

    async def stop_and_get_text(self):
        self.stopped = True
        return "ok"


def _fake_popen_writing_to_fifo(fifo_path, chunks, timing):
    """Build a fake ``subprocess.Popen`` that plays *chunks* into the FIFO
    on its own thread, standing in for ``arecord``."""

    def _popen(*args, **kwargs):
        proc = mock.MagicMock(spec=subprocess.Popen)
        proc.pid = 54321
        proc.terminate = mock.MagicMock()
        proc.wait = mock.MagicMock()
        proc.kill = mock.MagicMock()

        def write_chunks():
            with open(fifo_path, "wb") as f:
                for i, chunk in enumerate(chunks):
                    if i == 0:
                        timing["first_write_at"] = time.monotonic()
                    f.write(chunk)
                    f.flush()

        threading.Thread(target=write_chunks, daemon=True).start()
        return proc

    return _popen


class TestImmediatelyReleasedUtterance:
    def test_short_utterance_feeds_complete_audio_in_order(self, tmp_path):
        """An immediately-released short utterance reaches Deepgram in
        full, in order, with no chunk lost or duplicated."""
        chunks = [bytes([i % 256]) * 40 for i in range(8)]
        timing = {}
        dg = FakeDeepgramClient()

        session = PushToTalkSessionStreaming(
            transcriber=FakeTranscriber("unused"),
            typer=FakeTyper(),
            indicator=FakeIndicator(),
            audio_file=str(tmp_path / "fallback.wav"),
            env={"HOME": str(tmp_path)},
            deepgram_factory=lambda: dg,
        )

        fifo_path = f"/tmp/stt_stream_{os.getpid()}.fifo"
        popen = _fake_popen_writing_to_fifo(fifo_path, chunks, timing)

        with mock.patch.object(subprocess, "Popen", popen):
            assert session.start("en") is True
            # Give the writer thread and the real reader thread time to
            # move the whole (small) utterance before the key is released.
            deadline = time.monotonic() + 5
            while (len(dg.fed_chunks) < len(chunks)
                   and time.monotonic() < deadline):
                time.sleep(0.01)

            session.stop()

        assert b"".join(dg.fed_chunks) == b"".join(chunks)

    def test_capture_to_feed_delay_is_tens_of_milliseconds(self, tmp_path):
        """The first chunk reaches Deepgram in tens of ms, not the ~256ms
        it used to take to fill an 8192-byte blocking read."""
        chunks = [b"\x07" * 64]
        timing = {}
        dg = FakeDeepgramClient()

        session = PushToTalkSessionStreaming(
            transcriber=FakeTranscriber("unused"),
            typer=FakeTyper(),
            indicator=FakeIndicator(),
            audio_file=str(tmp_path / "fallback.wav"),
            env={"HOME": str(tmp_path)},
            deepgram_factory=lambda: dg,
        )

        fifo_path = f"/tmp/stt_stream_{os.getpid()}.fifo"
        popen = _fake_popen_writing_to_fifo(fifo_path, chunks, timing)

        with mock.patch.object(subprocess, "Popen", popen):
            assert session.start("en") is True
            deadline = time.monotonic() + 5
            while not dg.fed_at and time.monotonic() < deadline:
                time.sleep(0.005)

            assert dg.fed_at, "no chunk was ever fed to Deepgram"
            delay = dg.fed_at[0] - timing["first_write_at"]

            session.stop()

        assert delay < 0.15, (
            f"capture-to-feed delay was {delay * 1000:.1f}ms, expected "
            "well under the old ~256ms buffering delay"
        )
