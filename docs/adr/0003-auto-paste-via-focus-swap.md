# ADR 0003: Auto-Paste via temporary focus swap

**Date**: 2026-12-30
**Status**: Accepted (amended 2026-12-30: no-Target-Window default delivery contract pinned in #29)

## Context

Auto-Paste delivers a Transcription Session's text to a chosen Target Window (e.g. the pi terminal) while the user keeps working in another window (e.g. the browser). This machine runs KDE Plasma 6.6.7 on KWin Wayland, and both Chrome and Konsole are native Wayland clients. Wayland provides no protocol for injecting text or key events into an unfocused surface: input reaches only the focused window. KWin's VirtualKeyboard interface exposes only activation, not arbitrary text injection.

## Decision

### Default delivery (no Target Window armed)

Auto-Paste is disabled by default. Without a Target Window armed, a Transcription Session types its transcript into the focused window via the Inputter (`typer.type`, i.e. `xdotool type` with a trailing space). Empty or whitespace-only transcripts are a no-op. The shared delivery seam (`transcript_delivery.py`) makes this decision for both the streaming and coordinator push-to-talk paths; Continuous Feed Sessions never use it.

`COPY_TO_CLIPBOARD` is honoured on this unarmed path: when enabled, the Inputter copies the transcript to the clipboard alongside typing. If typing fails (timeout, non-zero exit, or any exception), the Inputter — and the seam, for unexpected Inputter exceptions — falls back to copying the transcript to the clipboard. Clipboard copy is always best-effort and never blocks or breaks a Transcription Session.

### Armed Auto-Paste

When a Target Window is armed, Auto-Paste:

1. Records the currently focused window.
2. Activates the Target Window via KWin scripting.
3. Types the text with `xdotool type` and sends Return with `xdotool key Return` (no trailing space).
4. Reactivates the previously focused window.

The transcript is copied unconditionally to the clipboard before the focus swap, so the full text remains available on every armed delivery path, including failure. Return is sent only after a clean, complete type of non-empty text. If the Target Window no longer exists, the binding is cleared and that delivery falls back to the clipboard only; subsequent sessions are unarmed again and type into the focused window. The binding is stored by KWin window identity and persists across service restarts until the window closes or the user disarms.

### Reversal from the original clipboard-only default (#14 → #19)

This ADR originally recorded clipboard-only as the no-Target-Window default (issue #14). Issue #19 deliberately reversed that decision because clipboard-only broke the primary workflow of dictating into pi while the browser stayed focused. Focused-window typing with `COPY_TO_CLIPBOARD` honoured and clipboard fallback on typing failure is the single no-Target-Window default delivery contract; clipboard retention remains the armed delivery path and the best-effort failure fallback.

## Considered Options

- **Background input injection** — impossible on Wayland without a compositor protocol; rejected.
- **Clipboard-only** — safe but breaks the workflow of dictating into pi while the browser stays focused; rejected as the no-Target-Window default and retained only as the armed/failure fallback.
- **Permanent focus change** — would steal focus from the browser; rejected.
- **Temporary focus swap** — chosen because it is the only reliable delivery route on this desktop; cost is brief focus flicker.
