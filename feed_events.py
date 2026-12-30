"""Transcript feed event vocabulary (NDJSON).

A Continuous Feed Session emits one JSON object per line.  Three event
types exist, and this module is the single place that defines them:

    {"type": "line", "text": "…"}    one final Deepgram segment
    {"type": "ping"}                 heartbeat after a silent spell
    {"type": "bye", "reason": "…"}   feed ended, with the reason

This is the vocabulary pi's transcript feed parses, so the shape must not
drift: adding a field here changes the wire format.
"""

import json

LINE = "line"
PING = "ping"
BYE = "bye"

# Why a feed stopped. These strings go on the wire inside the bye event.
REASON_USER = "user"            # Ctrl-C or SIGTERM
REASON_INPUT_ENDED = "input-ended"  # the audio input closed on its own
REASON_ERROR = "error"          # Deepgram, the sink, or arecord failed


def line(text):
    """A final transcript segment."""
    return {"type": LINE, "text": text}


def ping():
    """Heartbeat: the feed is alive but nothing has been said."""
    return {"type": PING}


def bye(reason):
    """The feed has ended, for *reason*."""
    return {"type": BYE, "reason": reason}


def encode(event):
    """Serialise *event* as a single-line JSON string (no trailing newline)."""
    return json.dumps(event)
