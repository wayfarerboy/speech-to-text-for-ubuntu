# ADR 0002: Feed Event Contract

**Date**: 2026-12-08
**Status**: Accepted

## Context

Feed mode emits transcript events instead of typing them. Until now the wire format — the `line` / `ping` / `bye` shapes, the `bye` reason vocabulary, the ordering guarantees and the Feed Sink behaviour — existed only in the bodies of the two closed tickets that built it (#9 *Continuous Feed Session with a live level bar*, #10 *`--stream-to` pipes the feed into the printed SSH command*). Anyone writing a consumer had to trust a summary rather than read a contract.

That is a real risk because this is a **wire contract**: every Feed Event crosses a process boundary to a consumer this repo does not control (pi's transcript feed), so a shape change breaks a reader silently. It was previously assumed this contract would be documented in a pi-toolbox ADR, which was never written.

This ADR records what feed mode actually guarantees, so a consumer can be implemented against it and a shape change is reviewed as a deliberate amendment rather than an incidental diff.

## Decision

### This repo owns the wire contract

`feed_events.py` is the single definition of the vocabulary, and this ADR is the prose contract that goes with it. Any change to an event's name, fields or meaning is a change to the wire format and requires amending this ADR.

The consuming side is **not** specified here. The pi-toolbox ADR slot (ADR 0069, reserved and still unwritten; the behaviour it is meant to describe currently lives only in `extensions/grill-with-docs-live/SETUP.md`) is the other half of the contract and should be read alongside this one. This repo states what it puts on the wire; pi states what it does with those events.

### Framing: one JSON object per line (NDJSON)

A Continuous Feed Session writes NDJSON: exactly one JSON object per line, each terminated by a newline and flushed immediately. There is no header, no enclosing array and no length prefix, so a reader consumes each Feed Event as it arrives instead of waiting for the session to end.

### The three Feed Event types

| `type` | Event | Meaning |
| --- | --- | --- |
| `line` | `{"type": "line", "text": "…"}` | One final Deepgram segment |
| `ping` | `{"type": "ping"}` | Heartbeat: the feed is alive but nothing has been said |
| `bye` | `{"type": "bye", "reason": "…"}` | The feed has ended, for `reason` |

The field names are exactly `type`, `text` and `reason`. `ping` carries no field beyond `type`; `bye` carries no field beyond `type` and `reason`.

A `line` event is written the moment its segment is finalised — no batching until stop — and its `text` is that segment's transcript string. Segments that are empty after trimming are not emitted.

### The `bye` reason vocabulary

`reason` is one of exactly three strings:

- **`user`** — the user stopped the feed: Ctrl-C or `SIGTERM`.
- **`input-ended`** — the audio input closed on its own (e.g. `arecord` exited or the capture FIFO closed) rather than the user stopping the session.
- **`error`** — the session failed: Deepgram, the Feed Sink, or `arecord`. The failure is reported by name and the CLI exits non-zero.

### Ordering guarantees

1. **`line` events arrive in arrival order.** They are written in the order the segments were finalised, one at a time, unbatched.
2. **`ping` is emitted only after a period of silence** — 5 seconds (the default heartbeat interval) with no other event written — so a reader never mistakes a quiet feed for a stale one.
3. **`bye` is strictly last.** It is written only after every segment that arrived during shutdown has been emitted, the heartbeat is stopped first so a `ping` can never land after it, and nothing follows it on the wire.
4. **`bye` is best effort.** When the Feed Sink itself is the thing that failed — or the session never started — there is nobody left to deliver a `bye` to, and the wire simply ends. A consumer must therefore treat end-of-stream as an end as well as waiting for `bye`.

### Feed Sink semantics

The Feed Sink is where Feed Events go. Three sinks exist, and the two non-default ones are **mutually exclusive** — supplying both is a usage error:

- **stdout**, the default.
- **`--out <file>`** — the same NDJSON written to a file (overwriting it), closed on stop.
- **`--stream-to '<command>'`** — the event stream written into another process's stdin. The command is one shell string started through the shell, so a pasted `ssh host 'cat >> topic-live.feed'` works verbatim. On stop, the command's stdin is closed, its exit status is waited for and reported.

**A dead sink ends the session rather than being retried.** A write that fails (a closed pipe, a full disk) is reported once and stops the feed; there is no reconnection and no retry loop. A `--stream-to` command that cannot start, or that exits non-zero mid-session, is likewise named and ends the session with a non-zero exit instead of recording into a pipe nobody drains.

### Anything else about feed mode is not part of the contract

The session's own mechanics — the capture FIFO, the indicator, exit codes, the CLI flags beyond the two above — are implementation. They may change without a wire break. The recording itself never types and never writes the clipboard.

## Alternatives considered

### Leave the contract in the closed tickets and the module docstring
Free, but invisible to a consumer: the shape would be known only to whoever happened to read the ticket thread, and a breaking change would be reviewed as an ordinary diff. Rejected because this repo cannot test the consumer, so the contract needs to be reviewable in its own right.

### Document the contract in the README only
The README is a usage document, and a second copy of the contract there drifts from `feed_events.py` the moment either is edited without the other. Rejected in favour of one ADR that the README links to.

### Duplicate the contract text in the pi-toolbox ADR
Two copies of one wire format in two repos drift independently, and neither is authoritative. Rejected: this repo states the wire, pi's ADR states the consuming behaviour, and each links to the other.

### A version field (or envelope) on every event
Would make future changes detectable, but adds surface no consumer currently reads and changes the shape today for a problem that has not occurred. Rejected; a shape change is instead an amendment to this ADR.

### One JSON array for the whole session
Only consumable once the session ends, which defeats a live feed. Rejected in favour of NDJSON.

## Consequences

- **Positive**: a consumer can be implemented against this ADR rather than a ticket summary. Wire changes are visible as ADR amendments. The README can describe usage and link here instead of carrying contract detail that drifts.
- **Negative**: the contract now exists in prose as well as in `feed_events.py`, so both must be kept in step; the feed-mode unit tests are the executable check that the code still matches.
- **Risk**: `bye` is best effort, so a consumer that waits only for `bye` can hang on a failed sink. Mitigated by stating end-of-stream as an end signal, and by the `ping` heartbeat bounding how long a reader waits for a sign of life.

## Confirmation against the implementation

The field names, reasons and ordering above were taken from tickets #9 and #10 and then checked against `feed_events.py`, `feed_sink.py`, `continuous_feed_session.py` and `scripts/stt_feed.py`. They agree, with two points the tickets leave implicit and this ADR makes explicit:

- The 5-second heartbeat is the **default** interval (`DEFAULT_HEARTBEAT_INTERVAL`), not a fixed wire constant: a consumer must not depend on exactly 5 seconds, only on *a period of silence* producing a `ping`.
- There is no `bye` when start-up fails or when the Feed Sink itself has died — hence ordering guarantee 4.
