# Auto-Paste to a Target Window

## Summary

Push-to-talk can deliver a transcript into a specific Target Window (the pi terminal) while the user keeps working in another window (the browser), then press Return to submit it. Without an armed Target Window, Transcript Sessions stay clipboard-only. See ADR 0003.

## Behaviour

- Default: clipboard-only, no typing into the focused window.
- `Alt + KEY_MEDIA` toggles arm/disarm. Arming opens KWin's native window picker; cancelling stays disarmed. The binding is remembered across service restarts.
- Armed: temporarily focus the Target Window via KWin, type the text with `xdotool`, send Return after a clean non-empty type, restore the previous focus. Clipboard still holds the text.
- Target closes: binding cleared, clipboard-only. Failures restore focus, never send Return, keep full text in clipboard.
- Binding: exact window instance; cleared on closure or disarm.

## Tickets

1. #14 Clipboard-only by default with a single transcript delivery seam
2. #15 Toggle Target Window with Alt + trigger key
3. #16 Auto-Paste into the armed Target Window
4. #17 Target loss and injection-failure handling
