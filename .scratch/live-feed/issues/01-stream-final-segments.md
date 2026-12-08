# 01 — Stream final Deepgram segments as they arrive

**What to build:** Final Deepgram segments become available to callers the moment Deepgram finalises them, instead of only when the stream is stopped. A caller registers a handler and receives each `is_final` transcript as it arrives, in order; interim results stay ignored. Push-to-talk keeps its current behaviour exactly: it accumulates the same segments and types them on key release. A standalone check feeds a pre-recorded WAV through the client and prints each segment as it finalises, before the stream stops, so this is verifiable without the key listener.

**Blocked by:** None — can start immediately.

**Status:** ready-for-agent
**GitHub:** [#8](https://github.com/wayfarerboy/speech-to-text-for-ubuntu/issues/8)

- [ ] `DeepgramStreamingClient` accepts an optional per-segment handler; each final transcript is delivered as soon as it arrives
- [ ] Delivery happens before `stop_and_get_text()` is called and preserves arrival order
- [ ] Interim (non-final) results are still ignored
- [ ] Accumulated text returned by `stop_and_get_text()` is unchanged, and the streaming push-to-talk session types the same result as today
- [ ] A standalone check streams a recorded WAV and prints segments live, before stopping
- [ ] Unit tests: two final segments in the fake socket fire the handler twice before stop; a handler that raises is logged and does not break the stream
