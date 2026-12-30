# 02: Toggle Target Window with Alt + trigger key

**What to build:** Alt + the existing trigger key opens KWin's native window picker and arms Auto-Paste on the chosen Target Window; pressing it again disarms Auto-Paste and returns delivery to the default focused-window typing. Cancelling the picker stays disarmed. Binding persists across service restarts.

**Blocked by:** #14

**Status:** ready-for-agent (#15)

- [ ] Alt + trigger opens a native KWin picker to choose the Target Window.
- [ ] Choosing a window arms Auto-Paste on that exact window instance; binding persists across a service restart.
- [ ] Pressing Alt + trigger while armed disarms Auto-Paste and returns delivery to the default focused-window typing.
- [ ] Cancelling the picker leaves Auto-Paste disarmed.
- [ ] Plain trigger still runs a normal Transcription Session; the separate secondary-language trigger still works.
- [ ] The modifier does not leak to the focused window.
