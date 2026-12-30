"""FifoAudioReader — the one unbuffered FIFO reader shared by every session.

Push-to-talk and feed mode both capture microphone audio the same way:
``arecord`` writes raw PCM into a FIFO and a background thread reads it.
Before this module existed, each session had its own copy of that reading
loop, and they had drifted apart — push-to-talk opened the FIFO with a
*blocking* read, which waits for a full 8192-byte chunk (~256ms at 16kHz/
16-bit mono) before the very first chunk ever reaches Deepgram, while feed
mode opened it non-blocking and delivered whatever had arrived so far.

:class:`FifoAudioReader` is that single implementation. It opens the FIFO
non-blocking and hands each chunk to a callback the moment it is captured —
no first-chunk buffering delay — while still draining the tail of the
recording after a stop is requested, so nothing is lost.
"""

import os

CHUNK_SIZE = 8192
POLL_INTERVAL = 0.05  # seconds between polls while no data is queued


class FifoAudioReader:
    """Read a FIFO without blocking, delivering each chunk as it arrives.

    Args:
        fifo_path: path to the FIFO to read.
        stop_event: a ``threading.Event``-like object; once set, the reader
            stops waiting for *new* writers but still drains any audio
            already queued until the writer closes (EOF).
        recorder_exited: optional ``() -> bool`` reporting whether the
            recording process has already exited without ever opening the
            FIFO (a start-up failure). Defaults to always ``False``.
        chunk_size: maximum bytes read per chunk.
        poll_interval: seconds to wait between polls while idle.
    """

    def __init__(self, fifo_path, stop_event, recorder_exited=None,
                 chunk_size=CHUNK_SIZE, poll_interval=POLL_INTERVAL):
        self._fifo_path = fifo_path
        self._stop_event = stop_event
        self._recorder_exited = recorder_exited or (lambda: False)
        self._chunk_size = chunk_size
        self._poll_interval = poll_interval
        self.input_ended = False

    def open(self):
        """Open the FIFO for reading without ever parking forever.

        A bare blocking ``open()`` on a FIFO waits until a writer appears,
        which is uncancellable: a failed start (no ``arecord``) would leave
        this reader stuck inside the open for good. Opening non-blocking
        returns at once even with no writer, so the caller can poll for
        data while honouring the stop event.
        """
        try:
            return open(self._fifo_path, "rb", buffering=0,
                        opener=self._nonblocking_opener)
        except OSError:
            return None

    @staticmethod
    def _nonblocking_opener(path, flags):
        return os.open(path, flags | os.O_NONBLOCK)

    def read_chunks(self, on_chunk, is_aborted=None, open_fn=None):
        """Feed each FIFO chunk to ``on_chunk(chunk)`` as it is captured.

        Returns once the writer closes (EOF) or ``is_aborted()`` reports a
        failed start. Keeps reading past a stop request until the writer
        actually closes, so the tail of the recording is never lost.

        Sets :attr:`input_ended` when the writer closed on its own (rather
        than the session having asked us to stop).

        ``open_fn`` overrides how the FIFO handle is obtained (defaults to
        :meth:`open`); callers use this to route the open through their own
        wrapper (e.g. for logging or test instrumentation).
        """
        is_aborted = is_aborted or (lambda: False)
        open_fn = open_fn or self.open

        fifo = open_fn()
        if fifo is None:
            return

        started = False
        with fifo:
            while True:
                if is_aborted():
                    break

                try:
                    chunk = fifo.read(self._chunk_size)
                except BlockingIOError:
                    chunk = None

                if chunk:
                    started = True
                    on_chunk(chunk)
                    continue

                if chunk == b"":
                    # FIFO read EOF: no writer is attached (or none is left).
                    if started:
                        # The writer closed under us: the input ended.
                        if not self._stop_event.is_set():
                            self.input_ended = True
                        break
                    if self._stop_event.is_set() or is_aborted():
                        # Starting failed, or we are stopping before any
                        # audio arrived: nothing left to drain.
                        break
                    if self._recorder_exited():
                        # The recorder came up and exited without opening
                        # the FIFO (e.g. a busy device): input never started.
                        self.input_ended = True
                        break
                    # No writer has opened the FIFO yet (recorder still
                    # starting): wait for the stop event rather than park in
                    # a blocking open forever.
                    self._stop_event.wait(self._poll_interval)
                    continue

                # Writer attached but no audio queued yet: wait briefly,
                # staying responsive to the stop event. While stopping keep
                # reading until the recorder closes, so the tail is drained.
                self._stop_event.wait(self._poll_interval)
