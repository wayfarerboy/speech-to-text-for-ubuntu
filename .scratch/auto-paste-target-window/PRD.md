# Auto-Paste to a Target Window

## Summary

Push-to-talk can deliver a transcript into a specific Target Window (the pi terminal) while the user keeps working in another window (the browser), then press Return to submit it. Without an armed Target Window, a Transcription Session types its transcript into the focused window by default (via the Inputter, honouring `COPY_TO_CLIPBOARD` and falling back to the clipboard when typing fails). See ADR 0003.

## Behaviour

- Default (no Target Window armed): type the transcript into the focused window via the Inputter. `COPY_TO_CLIPBOARD` copies the transcript to the clipboard alongside typing when enabled, and a typing failure falls back to the clipboard. Empty/whitespace-only transcripts are a no-op. Continuous Feed Sessions remain unaffected.
- `Alt + KEY_MEDIA` toggles arm/disarm. Arming opens KWin's native window picker; cancelling stays disarmed. The binding is remembered across service restarts.
- Armed: temporarily focus the Target Window via KWin, type the text with `xdotool`, send Return after a clean non-empty type, restore the previous focus. Clipboard still holds the text.
- Target closes: binding cleared and that delivery falls back to clipboard-only; the next session is unarmed and resumes focused-window typing. Other failures restore focus, never send Return, and keep the full text in the clipboard.
- Binding: exact window instance; cleared on closure or disarm.

## Delivery-contract reconciliation (#14 → #19)

#14 originally specified clipboard-only as the no-Target-Window default (focused window left untouched). #19 deliberately reversed that default: focused-window typing is the single no-Target-Window delivery contract, with `COPY_TO_CLIPBOARD` honoured and clipboard fallback on typing failure. Clipboard-only remains only the armed/failure fallback path. #29 recorded this reversal here, in ADR 0003, and in #14's acceptance criteria.

## Tickets

1. #14 Single transcript delivery seam with focused-window typing default (originally clipboard-only; reversed by #19)
2. #15 Toggle Target Window with Alt + trigger key
3. #16 Auto-Paste into the armed Target Window
4. #17 Target loss and injection-failure handling
