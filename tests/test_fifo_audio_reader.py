"""Tests for the shared FifoAudioReader (issue #11).

Push-to-talk and feed mode both read a FIFO through this one
implementation. These tests exercise it directly against a real FIFO so
the "immediate delivery, no buffering" behaviour is proven on the actual
reading path rather than a mock.
"""

import os
import threading
import time

from fifo_audio_reader import FifoAudioReader


def _make_fifo(tmp_path, name="audio.fifo"):
    path = str(tmp_path / name)
    os.mkfifo(path)
    return path


class TestImmediateDelivery:
    def test_first_chunk_delivered_without_256ms_buffering(self, tmp_path):
        """A single short write is handed to the callback in tens of ms,
        not after the ~256ms it takes to fill an 8192-byte read buffer."""
        fifo_path = _make_fifo(tmp_path)
        stop_event = threading.Event()
        reader = FifoAudioReader(fifo_path, stop_event, poll_interval=0.005)

        timing = {}

        def on_chunk(chunk):
            timing.setdefault("received_at", time.monotonic())
            timing.setdefault("chunk", chunk)

        def writer():
            with open(fifo_path, "wb") as f:
                timing["sent_at"] = time.monotonic()
                # A short write, far smaller than the 8192-byte chunk size
                # that used to force a blocking read to wait for more data.
                f.write(b"\x01\x02" * 50)
                f.flush()
                time.sleep(0.05)
                stop_event.set()

        writer_thread = threading.Thread(target=writer)
        writer_thread.start()
        reader.read_chunks(on_chunk)
        writer_thread.join(timeout=5)

        assert timing["chunk"] == b"\x01\x02" * 50
        delay = timing["received_at"] - timing["sent_at"]
        # Old blocking-read behaviour waited ~256ms for an 8192-byte chunk
        # to fill; the unbuffered reader delivers in tens of milliseconds.
        assert delay < 0.15, (
            f"capture-to-feed delay was {delay * 1000:.1f}ms, "
            "expected well under the old ~256ms buffering delay"
        )


class TestNoLossNoDuplication:
    def test_short_utterance_released_immediately_is_complete_and_in_order(
        self, tmp_path,
    ):
        """An immediately-released short utterance yields the complete
        audio, in order, with no chunk lost or duplicated."""
        fifo_path = _make_fifo(tmp_path)
        stop_event = threading.Event()
        reader = FifoAudioReader(fifo_path, stop_event, poll_interval=0.005)

        written_chunks = [bytes([i % 256]) * 37 for i in range(10)]
        received = []

        def on_chunk(chunk):
            received.append(chunk)

        def writer():
            with open(fifo_path, "wb") as f:
                for chunk in written_chunks:
                    f.write(chunk)
                    f.flush()
                # Simulate the key being released immediately: signal stop
                # right as the last byte lands, then close the writer.
                stop_event.set()

        writer_thread = threading.Thread(target=writer)
        writer_thread.start()
        reader.read_chunks(on_chunk)
        writer_thread.join(timeout=5)

        assert b"".join(received) == b"".join(written_chunks)

    def test_stop_before_any_audio_drains_nothing_lost(self, tmp_path):
        """Stopping before the writer ever opens the FIFO ends cleanly."""
        fifo_path = _make_fifo(tmp_path)
        stop_event = threading.Event()
        stop_event.set()
        reader = FifoAudioReader(fifo_path, stop_event, poll_interval=0.005)

        received = []
        reader.read_chunks(received.append)

        assert received == []
        assert reader.input_ended is False


class TestRecorderExited:
    def test_recorder_exited_without_writer_marks_input_ended(self, tmp_path):
        fifo_path = _make_fifo(tmp_path)
        stop_event = threading.Event()
        reader = FifoAudioReader(
            fifo_path, stop_event, recorder_exited=lambda: True,
            poll_interval=0.005,
        )

        received = []
        reader.read_chunks(received.append)

        assert received == []
        assert reader.input_ended is True
