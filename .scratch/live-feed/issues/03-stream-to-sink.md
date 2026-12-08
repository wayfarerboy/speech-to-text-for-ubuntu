# 03 — `--stream-to` pipes the feed into the printed SSH command

**What to build:** `--stream-to` lets the Continuous Feed Session write its NDJSON straight into another process's stdin — specifically the `ssh … 'cat >> …-live.feed'` command pi prints in feed mode. The whole command is one shell string, so the user pastes exactly what pi shows. The session starts the command, writes every event to its stdin, and on stop closes stdin, waits for the command to exit and reports how it ended. If the command cannot start, or dies mid-session, the session names the failure and stops instead of recording into a pipe nobody reads.

End-to-end: pi runs `/grill-live --feed <topic>`, the user runs the laptop feed with `--stream-to '<pasted command>'`, speaks, sees `line` events appear on the pi host, and Ctrl-C on the laptop ends the feed with `bye` so pi shows `ENDED`.

**Blocked by:** [02 — Continuous feed session with a live level bar](02-continuous-feed-session.md)

**Status:** ready-for-agent
**GitHub:** [#10](https://github.com/wayfarerboy/speech-to-text-for-ubuntu/issues/10)

- [ ] `--stream-to '<shell command>'` is accepted as one string and started via the shell, so a pasted `ssh … 'cat >> …'` works verbatim
- [ ] Every event writes to the command's stdin, in the same NDJSON shape as stdout/file mode
- [ ] Stopping closes stdin and waits for the command to exit, reporting its exit status
- [ ] A command that cannot start, or exits non-zero before the session stops, is named and makes the session exit non-zero
- [ ] A broken pipe (reader gone) is reported once, not as a crash or endless retry
- [ ] `--stream-to` and `--out` are mutually exclusive, with a clear error
- [ ] End-to-end demo: `/grill-live --feed` on the pi host shows `line` events and `ENDED` after `bye`
- [ ] Unit tests with an injected process factory: events reach stdin, stdin closes on stop, exit status reported, failure to start named
