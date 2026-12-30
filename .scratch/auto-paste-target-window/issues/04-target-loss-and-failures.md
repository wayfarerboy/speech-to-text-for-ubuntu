# 04: Target loss and injection-failure handling

**What to build:** A closed Target Window is detected through KWin and its binding is cleared, so the next Transcription Session returns to normal focused-window typing. Failed activation or partial typing restores previously focused window, never sends Return, and leaves the full transcript in clipboard. Failures clearly logged.

**Blocked by:** #16

**Status:** ready-for-agent (#17)

- [ ] Closing the Target Window clears the binding; the next Transcription Session types into the focused window normally.
- [ ] If activation fails or the Target Window disappears mid-delivery, the previously focused window is focused again.
- [ ] Return is never sent when the transcript is empty, typing fails, or typing is incomplete.
- [ ] The full transcript remains in the clipboard on every failure path.
- [ ] Logs clearly distinguish "target gone" from a failed focus swap or injection failure.
