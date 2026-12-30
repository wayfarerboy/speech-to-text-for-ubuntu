# Auto-Paste to a Target Window — Map

- #14 → #15 → #16 → #17
- #14's initial clipboard-only default was reversed by #19: the no-Target-Window default is focused-window typing via the Inputter, honouring `COPY_TO_CLIPBOARD` with clipboard fallback on typing failure. Clipboard-only remains only the armed/failure fallback path.
- #20 syncs the docs and the #16/#17 acceptance criteria with that restored default
- ADR: docs/adr/0003-auto-paste-via-focus-swap.md
- Glossary: Target Window, Auto-Paste
