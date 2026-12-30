# 01: Clipboard-only by default with a single transcript delivery seam

**What to build:** One transcript delivery path shared by streaming and non-streaming push-to-talk. With no armed Target Window, a Transcription Session copies its transcript to the clipboard and types nothing into the focused window.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent (#14)

- [ ] Streaming and coordinator push-to-talk paths share the same delivery decision.
- [ ] With no Target Window armed, the transcript is copied to the clipboard and the focused window is left untouched.
- [ ] Clipboard copy remains best-effort and never blocks or breaks a Transcription Session.
- [ ] Continuous Feed Sessions remain unaffected.
