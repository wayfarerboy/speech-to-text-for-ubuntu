# ADR 0003: Auto-Paste via temporary focus swap

**Date**: 2026-12-30
**Status**: Accepted

## Context

Auto-Paste delivers a Transcription Session's text to a chosen Target Window (e.g. the pi terminal) while the user keeps working in another window (e.g. the browser). This machine runs KDE Plasma 6.6.7 on KWin Wayland, and both Chrome and Konsole are native Wayland clients. Wayland provides no protocol for injecting text or key events into an unfocused surface: input reaches only the focused window. KWin's VirtualKeyboard interface exposes only activation, not arbitrary text injection.

## Decision

Auto-Paste is disabled by default; without a Target Window a Transcription Session leaves text in the clipboard only.

When a Target Window is armed, Auto-Paste:

1. Records the currently focused window.
2. Activates the Target Window via KWin scripting.
3. Types the text with `xdotool type` and sends Return with `xdotool key Return` (no trailing space).
4. Reactivates the previously focused window.

Return is sent only after a clean, complete type of non-empty text. If the Target Window no longer exists, the binding is cleared and the session is clipboard-only. The binding is stored by KWin window identity and persists across service restarts until the window closes or the user disarms.

## Considered Options

- **Background input injection** — impossible on Wayland without a compositor protocol; rejected.
- **Clipboard-only** — safe but breaks the workflow of dictating into pi while the browser stays focused; rejected as the only mode.
- **Permanent focus change** — would steal focus from the browser; rejected.
- **Temporary focus swap** — chosen because it is the only reliable delivery route on this desktop; cost is brief focus flicker.
