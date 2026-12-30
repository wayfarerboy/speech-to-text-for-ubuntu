# 03: Auto-Paste into the armed Target Window

**What to build:** While a Target Window is armed, a Transcription Session remembers current focus, activates the Target Window via KWin, types the text, sends Return only after a clean non-empty type, then restores previous focus. Clipboard still receives the text. Works for focused, unfocused, minimized, or other-desktop Target Windows.

**Blocked by:** #15

**Status:** ready-for-agent (#16)

- [ ] With Auto-Paste armed and the Target Window alive, the transcript appears in the Target Window followed by Return.
- [ ] The previously focused window is focused again after delivery.
- [ ] The transcript is still available in the clipboard.
- [ ] With Auto-Paste disarmed, no Auto-Paste occurs; delivery uses the default focused-window typing.
- [ ] Minimized and other-desktop Target Windows are activated and previous window/desktop state restored.
- [ ] Focus swap is as short as possible and types only text and Return.
