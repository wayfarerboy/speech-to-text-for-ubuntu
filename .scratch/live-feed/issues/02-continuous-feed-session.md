# 02 — Continuous feed session with a live level bar

**What to build:** A Continuous Feed Session: one long-running Deepgram stream the user starts and stops explicitly, which emits transcript events as NDJSON instead of typing them. On start the spectrogram indicator appears and stays visible for the whole session, tracking the live microphone level. Every final segment becomes a `line` event immediately; after a few seconds without a line a `ping` heartbeat is emitted; stopping (Ctrl-C, SIGTERM, or end of input) sends a final `bye` with a reason and shuts the stream down cleanly. Events go to stdout by default, or to a file with `--out`. Nothing is typed into the focused window, and the key listener's F16/F17 push-to-talk behaviour is untouched.

Event shape, one JSON object per line: `{"type":"line","text":"…"}`, `{"type":"ping"}`, `{"type":"bye","reason":"…"}`. This is the vocabulary pi's transcript feed already parses (pi-toolbox ADR 0069, `extensions/grill-with-docs-live/SETUP.md`).

**Blocked by:** [01 — Stream final Deepgram segments as they arrive](01-stream-final-segments.md)

**Status:** ready-for-agent
**GitHub:** [#9](https://github.com/wayfarerboy/speech-to-text-for-ubuntu/issues/9)

- [ ] A CLI starts a Continuous Feed Session, streams to stdout, and stops on Ctrl-C/SIGTERM
- [ ] `--out <path>` writes the same NDJSON to a file instead of stdout
- [ ] Each final segment is written as one `line` event as it arrives, in order — no batching until stop
- [ ] A `ping` event is written after 5 seconds with no line, so a reader never sees the feed as stale
- [ ] Stopping writes a final `bye` with a reason, closes the stream, removes the FIFO, and exits 0
- [ ] The spectrogram indicator is visible for the whole session and hidden on stop
- [ ] Nothing is typed and no clipboard write happens in feed mode
- [ ] Key listener F16/F17 push-to-talk is unchanged
- [ ] Deepgram failures are reported by name and exit non-zero rather than silently producing an empty feed
- [ ] Unit tests with fake Deepgram client, fake sink and fake indicator: event order, heartbeat, bye-on-stop, no typing
