#!/usr/bin/env python3
"""Continuous Feed Session CLI — stream Deepgram transcripts as NDJSON.

Feed mode is the opposite of push-to-talk: nothing is typed, nothing hits
the clipboard.  Each final Deepgram segment becomes one JSON line, so a
reader (pi's transcript feed) can consume the transcript live.

    stt_feed.py                       # events to stdout
    stt_feed.py --out feed.ndjson     # events to a file
    stt_feed.py --stream-to '<cmd>'   # events into another process's stdin
    stt_feed.py --no-indicator        # headless

Event shapes::

    {"type": "line", "text": "…"}
    {"type": "ping"}                  # after 5s of silence
    {"type": "bye", "reason": "…"}    # last event, always

Stops on Ctrl-C or SIGTERM.  Exit 0 on a clean stop, 1 if the feed failed.
"""

import argparse
import logging
import os
import signal
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import feed_events  # noqa: E402
from continuous_feed_session import ContinuousFeedSession  # noqa: E402
from feed_sink import FileSink, ProcessSink, StdoutSink  # noqa: E402
from indicator_adapter import NullIndicator, ProcessIndicator  # noqa: E402

logger = logging.getLogger(__name__)

INDICATOR_SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "scripts", "recording_indicator.py",
)

POLL_SECONDS = 0.1


def build_parser():
    parser = argparse.ArgumentParser(
        description="Stream Deepgram transcripts as NDJSON (feed mode).",
    )
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument(
        "--out",
        metavar="PATH",
        help="Write NDJSON events to PATH instead of stdout.",
    )
    dest.add_argument(
        "--stream-to",
        metavar="COMMAND",
        help=(
            "Pipe NDJSON events into COMMAND's stdin, started via the shell. "
            "Paste the command pi prints, e.g. ssh host 'cat >> feed'. "
            "Mutually exclusive with --out."
        ),
    )
    parser.add_argument(
        "--no-indicator",
        action="store_true",
        help="Do not show the recording indicator.",
    )
    return parser


def parse_args(argv=None):
    """Parse CLI arguments (*argv* excludes the program name)."""
    return build_parser().parse_args(argv)


def build_sink(args, process_factory=None):
    """Return the sink for *args*: file, downstream process, or stdout."""
    if args.out:
        return FileSink(args.out)
    if args.stream_to:
        return ProcessSink(args.stream_to, process_factory=process_factory)
    return StdoutSink()


def build_indicator(args, env):
    """Return a real spectrogram indicator, or a no-op one."""
    if args.no_indicator:
        return NullIndicator()
    return ProcessIndicator(INDICATOR_SCRIPT, sys.executable, env)


def _install_signal_handlers(stop_event):
    """Turn SIGINT/SIGTERM into a clean stop."""

    def _handle(signum, _frame):
        logger.info("Signal %s received — stopping feed", signum)
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):
            pass  # not the main thread (tests)


def run(args, session_factory=None, env=None, install_signals=True,
        process_factory=None):
    """Run a feed session to completion.  Returns the process exit code."""
    env = env if env is not None else os.environ.copy()
    try:
        sink = build_sink(args, process_factory=process_factory)
    except Exception as exc:
        logger.error(
            "--stream-to failed to start: %s: %s", type(exc).__name__, exc,
        )
        return 1
    indicator = build_indicator(args, env)
    make_session = session_factory or (
        lambda **kwargs: ContinuousFeedSession(**kwargs)
    )
    session = make_session(sink=sink, indicator=indicator, env=env)

    stop_event = threading.Event()
    if install_signals:
        _install_signal_handlers(stop_event)

    reason = feed_events.REASON_USER
    try:
        started = session.start()
        while started and not stop_event.wait(POLL_SECONDS):
            if session.failure:
                reason = feed_events.REASON_ERROR
                break
            if session.input_ended:
                reason = feed_events.REASON_INPUT_ENDED
                break
    except KeyboardInterrupt:
        reason = feed_events.REASON_USER
    finally:
        session.stop(reason)
        # Close the sink here too: a session that dies mid-stop must still
        # release the downstream process's stdin so it can exit.
        try:
            sink.close()
        except Exception as exc:
            logger.warning("Closing feed sink failed: %s", exc)

    if session.failure:
        logger.error("Feed failed: %s", session.failure)
        return 1

    if not getattr(sink, "ok", True):
        logger.error(
            "--stream-to command exited %s — events may not have been delivered",
            getattr(sink, "exit_status", "?"),
        )
        return 1
    if isinstance(sink, ProcessSink) and sink.exit_status == 0:
        logger.info("--stream-to command exited 0 — all events delivered")
    return 0


def main(argv=None):
    """Entry point: parse args, run the feed, return an exit code."""
    args = parse_args(argv)
    return run(args)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if not config.streaming_enabled():
        print(
            "error: DEEPGRAM_API_KEY is not set — feed mode needs Deepgram",
            file=sys.stderr,
        )
        sys.exit(1)
    sys.exit(main())
