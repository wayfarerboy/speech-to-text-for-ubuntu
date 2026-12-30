# 01: Single transcript delivery seam with focused-window typing default

**What to build:** One transcript delivery path shared by streaming and non-streaming push-to-talk. With no armed Target Window, a Transcription Session types its transcript into the focused window via the Inputter, honouring `COPY_TO_CLIPBOARD` and falling back to the clipboard when typing fails. (This supersedes the original #14 clipboard-only default, which #19 deliberately reversed.)

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent (#14)

- [x] Streaming and coordinator push-to-talk paths share the same delivery decision.
- [x] With no Target Window armed, the transcript is typed into the focused window via the Inputter; `COPY_TO_CLIPBOARD` copies to the clipboard alongside typing when enabled, and typing failure falls back to the clipboard.
- [x] Empty/whitespace-only transcripts are a no-op.
- [x] Clipboard copy remains best-effort and never blocks or breaks a Transcription Session.
- [x] Continuous Feed Sessions remain unaffected.
