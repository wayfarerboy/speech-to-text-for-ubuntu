# Live Transcript Feed — PRD

**Status:** `ready-for-agent`

## Problem

pi can run a grill on a machine with no microphone by reading a live transcript feed from the laptop that has one. The laptop repo cannot produce that feed today: push-to-talk only types text after key release, and the Deepgram client only returns accumulated text when the stream stops. There is also no way to pipe events into the `ssh … 'cat >> …-live.feed'` command pi prints, so a user would have to build the feed path by hand.

## Solution

Add a Continuous Feed Session beside the existing push-to-talk workflow, in three tracer bullets:

1. Deliver each final Deepgram segment as it arrives, instead of only at stop. Push-to-talk keeps its exact behaviour.
2. A Continuous Feed Session with a CLI: NDJSON `line`/`ping`/`bye` events to stdout or a file, the live spectrogram visible for the whole session, nothing typed.
3. `--stream-to '<shell command>'`, so the session's events go straight into the pasted `ssh … 'cat >> …'` command and a dropped pipe is reported by name.

The event vocabulary is the one pi already parses — see pi-toolbox ADR 0069 (`docs/adr/0069-a-grill-live-feed-is-a-transcript-event-stream.md`) and `extensions/grill-with-docs-live/SETUP.md` in that repo.

## Out of scope

- A hotkey that toggles the Continuous Feed Session — CLI start/stop is v1; this becomes its own ticket later
- Typing or clipboard writes in feed mode
- Deepgram interim results
- Reconnecting or backfilling after a dropped Deepgram socket — fail loudly instead
- Any change to F16/F17 push-to-talk
- Multiple concurrent feeds

## Tickets

- [01 — Stream final Deepgram segments as they arrive](issues/01-stream-final-segments.md)
- [02 — Continuous feed session with a live level bar](issues/02-continuous-feed-session.md)
- [03 — `--stream-to` pipes the feed into the printed SSH command](issues/03-stream-to-sink.md)
