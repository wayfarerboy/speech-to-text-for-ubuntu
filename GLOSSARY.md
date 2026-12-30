# Speech-to-Text for Ubuntu

Push-to-talk speech-to-text for Ubuntu desktops. Press a hotkey, speak, release — transcribed text is typed into the focused window.

## Language

**Transcription Session**:
One complete push-to-talk cycle: key press → recording → transcription → text input.
_Avoid_: Recording, session (overloaded)

**Key Listener**:
The process that reads `/dev/input` events (needs root or `input` group) and spawns coordinators. Never blocks on transcription or typing. Runs as a user systemd service with `SupplementaryGroups=input`.
_Avoid_: Hotkey daemon, input watcher

**Coordinator**:
A short-lived per-session process (runs as the desktop user) that transcribes audio via the STT server and types the result into the focused window. Timeout-killed if it hangs.
_Avoid_: Worker, client, transcription runner

**STT Server**:
The long-lived Whisper model server listening on a Unix socket. Loads models once at startup, handles transcription requests.
_Avoid_: Speech-to-text server, Whisper server

**Indicator**:
The persistent semi-transparent overlay window showing recording spectrogram and processing animation. Signal-driven (SIGUSR1/SIGUSR2/SIGTERM).
_Avoid_: Recording indicator, overlay

**Inputter**:
The typing mechanism that injects text into the focused window via `xdotool` (X11) or `wtype` (Wayland). Part of the coordinator, not a separate process.
_Avoid_: Text typer, key injector

**Target Window**:
The specific window instance selected to receive **Auto-Paste** output. Its closure clears the selection.
_Avoid_: Focus window, paste target, destination

**Auto-Paste**:
Delivering a **Transcription Session**'s text, followed by Return, into the **Target Window**. Opt-in via arming a Target Window; disarmed by default, so sessions type into the focused window as usual.
_Avoid_: Auto-type, auto-send

**Target Window toggle**:
Alt + the existing trigger key. Opens KWin's native window picker to arm a **Target Window**; pressing it again while armed disarms Auto-Paste and returns delivery to the default focused-window typing. Cancelling the picker leaves Auto-Paste disarmed. Mapped by input-remapper to its own dedicated key code, separate from the plain and secondary-language triggers, so Alt never reaches the focused window.
_Avoid_: Picker hotkey, window-select combo

**Continuous Feed Session**:
One long-running Deepgram stream the user starts and stops explicitly, which emits transcript events instead of typing them. Runs alongside push-to-talk and never touches the focused window.
_Avoid_: Feed mode session, streaming session (that is push-to-talk's streaming backend)

**Feed Event**:
One NDJSON object written by a Continuous Feed Session: `line` (a final segment), `ping` (heartbeat after silence), or `bye` (last event, with a reason).
_Avoid_: Message, record

**Feed Sink**:
Where feed events go: stdout by default, a file with `--out`, or another process's stdin with `--stream-to`. A dead sink ends the session rather than being retried.
_Avoid_: Output, target, destination
