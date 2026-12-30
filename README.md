# Fast push-to-talk speech-to-text for Ubuntu

> **Fork** of [CDNsun/speech-to-text-for-ubuntu](https://github.com/CDNsun/speech-to-text-for-ubuntu) —  
> originally created by [CDNsun s.r.o.](https://cdnsun.com) under the MIT license.
> This fork adds architectural improvements: consolidated configuration,  
> extracted `TranscriptionClient` / `TextTyper` / `PushToTalkSession` modules,  
> and a testable session state machine for the key listener.

This project gives Ubuntu a practical push-to-talk speech-to-text workflow. You hold a key, speak, release the key, and the transcript is typed into the focused window. When `COPY_TO_CLIPBOARD` is enabled (the default) the transcript is also copied to the clipboard. Target Window Auto-Paste is opt-in: when you arm a Target Window (see [Target Window / Auto-Paste](#target-window--auto-paste) below), the transcript is delivered to that window instead and always kept in the clipboard.

The main goal is low-latency local transcription that is still usable on ordinary hardware. In practice, this setup can be fast enough for live work even on a laptop without a dedicated GPU. On CPU-only hardware, transcription can still complete in under two seconds, which makes it practical for live communication with an AI agent or any other text interface without typing.

The project is built from four parts. `servers/key_listener.py` listens for a hotkey, starts recording on key press, spawns a coordinator on key release, and returns to listening immediately. `servers/speech_to_text_server.py` runs a local Unix socket server and performs speech-to-text with faster-whisper. `scripts/stt_coordinator.py` sends the recorded audio to the server, receives the transcript, and types it into the focused window with `xdotool` (copying it to the clipboard when `COPY_TO_CLIPBOARD` is enabled); when a Target Window is armed, it delivers into that window via Auto-Paste instead. `scripts/recording_indicator.py` shows a live audio spectrogram while recording and a processing animation during transcription.

Target Window arming requires KDE Plasma/KWin (see [ADR 0003](docs/adr/0003-auto-paste-via-focus-swap.md)): the KWin window picker is available on Kubuntu (KDE) and unavailable on Kali and plain Ubuntu 24.04 LTS. The default focused-window typing and clipboard copy work on all three.

## How it works

1. You press and hold a hotkey, for example `F16`
2. `key_listener.py` starts recording audio with `arecord` and launches a live spectrogram overlay
3. You release the key
4. The spectrogram switches to a processing animation while transcription runs
5. The key listener spawns `stt_coordinator.py` (as the desktop user)
6. The coordinator sends the audio file path and language to `speech_to_text_server.py`
7. The server loads the audio and runs faster-whisper
8. The coordinator receives the transcript, kills the indicator overlay
9. The transcript is delivered: by default it is typed into the focused window (and copied to the clipboard when `COPY_TO_CLIPBOARD` is enabled). If a Target Window is armed, Auto-Paste types the text into that window followed by Return and always copies it to the clipboard (see [Target Window / Auto-Paste](#target-window--auto-paste))
10. After typing, modifier keys are automatically released to prevent stuck keys

## Installation on a fresh Ubuntu system

Start by installing the required system packages:

```bash
sudo apt update
sudo apt install -y \
  git \
  python3 \
  python3-venv \
  libsndfile1 \
  xdotool \
  xclip \
  wl-clipboard \
  input-remapper \
  alsa-utils \
  python3-evdev \
  python3-tk \
  evtest
```

`xdotool` is used to type the transcript into the focused window by default, and into an armed Target Window for Auto-Paste (see [Target Window / Auto-Paste](#target-window--auto-paste)). `xclip` is used for clipboard copy on X11, while `wl-clipboard` provides clipboard support on Wayland — the clipboard copy follows `COPY_TO_CLIPBOARD` on the default focused-window typing path, happens unconditionally when a Target Window is armed, and is always attempted as a fallback if typing fails. `input-remapper` is strongly recommended for creating a reliable trigger key such as `F16`, and `evtest` helps you find the correct input device path. `python3-tk` is required by the recording indicator overlay. `libsndfile1` is required by the Python `soundfile` package.

The `qdbus6` binary and KWin's D-Bus interface (`org.kde.KWin`) are used by the Target Window window picker (and by Auto-Paste's focus swap) to ask KWin for the chosen window and to activate it. `org.kde.KWin` is provided by KDE Plasma/KWin, so Target Window arming requires KDE Plasma/KWin (see [ADR 0003](docs/adr/0003-auto-paste-via-focus-swap.md)); `qdbus6` and KWin are not needed for the default focused-window typing and clipboard workflow. On a non-KDE desktop or a KDE system without the `qdbus6` binary, the Target Window toggle arms nothing — the picker failure is caught and logged, nothing crashes, and delivery stays at the default focused-window typing.

Clone the repository. The examples below assume the project is stored in `~/speech-to-text-for-ubuntu` and the virtual environment is `~/venv`. If your username or paths differ, adjust the configuration values in the scripts accordingly.

```bash
cd ~
git clone https://github.com/CDNsun/speech-to-text-for-ubuntu.git
cd ~/speech-to-text-for-ubuntu
```

Then create a Python virtual environment and install the Python dependencies from `requirements.txt`:

```bash
python3 -m venv ~/venv
~/venv/bin/pip install --upgrade pip
~/venv/bin/pip install -r ~/speech-to-text-for-ubuntu/requirements.txt
```

The Python packages used by the project are `numpy`, `soundfile`, `faster-whisper`, and `sounddevice`.

## Configure input-remapper

This project is designed around using `input-remapper`. A setup script automates the configuration:

```bash
sudo python3 deploy/setup-input-remapper.py
```

The script:
1. Lists available keyboard devices and lets you pick one
2. Computes the `origin_hash` automatically (no manual hex editing)
3. Creates a preset mapping your chosen key → `KEY_F16` (and optionally `KEY_F17` for a second language), plus Alt + that key → `KEY_F18` for the Target Window arm/disarm toggle
4. Enables autoload so the preset loads on boot

If you prefer to configure manually, create an input-remapper preset that maps your trigger key to `KEY_F16` / `KEY_F17` and maps Alt + that trigger key to `KEY_F18` (the dedicated Target Window toggle key code, separate from the plain and secondary-language triggers so Alt never reaches the focused window), then enable autoload. The key listener auto-discovers input-remapper's virtual keyboard device by name.

## Configure the key listener

Open `servers/key_listener.py` and review the configuration values near the top of the file.

In particular, you will usually want to adjust:

- `DEVICE_NAME`, default `"input-remapper keyboard"` — the key listener auto-discovers the event device by name, so this rarely needs changing
- `USER`, for example `amara`
- `USER_DISPLAY`, usually `:0`
- `USER_WAYLAND_DISPLAY`, empty for X11 and something like `wayland-0` for Wayland
- `STATIC_XAUTHORITY`, if needed
- `PROCESS_FOR_XAUTH_COPY`, default example `/usr/bin/ksmserver`
- `PRIMARY_LANGUAGE`, default `en`
- `SECONDARY_LANGUAGE`, optional, default `cs`

Script paths (client, indicator) and the Python virtual environment are derived automatically from this script's location and the user's home directory — no hardcoded paths to edit.

The key listener needs access to `/dev/input/event*` — either run as root or add your user to the `input` group (`sudo usermod -a -G input $USER`), then log out and back in.

## Configure the speech-to-text server

Open `servers/speech_to_text_server.py` and review the Whisper configuration.

The most important settings are:

- `PRIMARY_LANGUAGE_MODEL`, default `small`
- `SECONDARY_LANGUAGE_MODEL`, default `medium`
- `SECONDARY_MODEL_LANGUAGES`, default `("cs",)`
- `COMPUTE_TYPE`, default `int8`
- `WHISPER_CPU_THREADS`, default `8`
- `INITIAL_PROMPT_EN`
- `INITIAL_PROMPT_CS`

The server supports a primary model for the default path and an optional secondary model for selected languages. This allows you to keep the common case fast while still using a larger model where accuracy matters more.

## Why there are two buttons

The second button is optional, but it is a very practical part of the design.

One common setup is to use one button for English and another button for (for example) Czech. In that case, the selected button already tells the system which language is expected, so the correct language code can be passed directly to Whisper. That means the model does not need to rely on language autodetection first.

It is also useful because different languages may benefit from different model sizes. A smaller model may already be fast and accurate enough for English, while a larger model may give better results for Czech. Since larger models are usually slower, this split lets you keep one fast path and one higher-quality path.

Because of that, the two-button design is useful not only as a two-language setup, but also as a two-mode setup. One path can be optimized for speed, while the other can be optimized for accuracy.

By default, the primary model is used for most languages, and the secondary model is used only for the languages listed in `SECONDARY_MODEL_LANGUAGES`.

## Clipboard behavior

By default a Transcription Session types the transcript into the focused window. `COPY_TO_CLIPBOARD` controls whether the transcript is also copied to the clipboard on that default path. Leave it enabled in `config.py` to type and copy:

```python
COPY_TO_CLIPBOARD = "yes"
```

Set it to an empty string to type without copying on success:

```python
COPY_TO_CLIPBOARD = ""
```

If `xdotool` typing fails or times out, the transcript is copied to the clipboard as a fallback regardless of `COPY_TO_CLIPBOARD`, so it is still available to paste manually.

When a Target Window is armed, the transcript is always copied to the clipboard before Auto-Paste runs, regardless of `COPY_TO_CLIPBOARD`, so the full text stays available if the focus swap or injection fails.

## Recording indicator

A visual overlay appears while recording and during transcription. It shows:

- **While holding the key:** a live rainbow spectrogram — mirror-symmetric frequency bars with speech frequencies centred. Requires `python3-tk` and `sounddevice`+`numpy` (installed via the project's `requirements.txt` for the virtual environment).
- **During transcription:** a white sine-wave scroll animation, replacing the spectrogram until the text is pasted.

The indicator is click-through (passes all mouse events to windows underneath), borderless, always-on-top, and automatically positions on the monitor where your pointer is. It disappears as soon as the transcript is ready, before any clipboard copy or typing happens, so it never obscures anything.

## Usage

Start the speech-to-text server as your normal desktop user:

```bash
~/venv/bin/python3 ~/speech-to-text-for-ubuntu/servers/speech_to_text_server.py
```

This starts a Unix socket server at:

```text
/tmp/stt_server.sock
```

Then start the key listener. If your user is in the `input` group:

```bash
~/venv/bin/python3 ~/speech-to-text-for-ubuntu/servers/key_listener.py
```

Or as root if you haven't set up the `input` group:

```bash
sudo python3 ~/speech-to-text-for-ubuntu/servers/key_listener.py
```

Once both processes are running, press and hold your trigger key, speak, and release the key. The recorded audio is transcribed and the resulting text is typed into the focused window. If `COPY_TO_CLIPBOARD` is enabled (the default), the transcript is also copied to the clipboard for pasting elsewhere. If you've armed a Target Window (see [Target Window / Auto-Paste](#target-window--auto-paste)), Auto-Paste delivers the text into that window instead and always keeps it in the clipboard.

By default, `F16` is used for the primary language and primary model path, while `F17` can be used for the secondary language and secondary model path. If `SECONDARY_LANGUAGE` is empty, only `F16` is used.

To arm a Target Window, press **Alt + your trigger key**. This opens KWin's native window picker: choosing a window arms Auto-Paste on that exact window instance, pressing the same combination again while armed disarms Auto-Paste and returns delivery to the default focused-window typing, and cancelling the picker leaves Auto-Paste disarmed. The binding persists across service restarts until the window closes or you disarm it. See [Target Window / Auto-Paste](#target-window--auto-paste) for the full delivery behavior.

Typing into the focused window (and Auto-Paste's focus swap) is implemented with `xdotool`, which is primarily an X11-oriented solution. Clipboard copy supports both X11 and Wayland, but automatic typing may be more reliable in X11 sessions.

## Target Window / Auto-Paste

Without an armed Target Window, a Transcription Session uses the default focused-window delivery: the transcript is typed into the currently focused window with `xdotool type` (appending a trailing space), and is copied to the clipboard when `COPY_TO_CLIPBOARD` is enabled; if typing fails, delivery falls back to the clipboard. ([ADR 0003](docs/adr/0003-auto-paste-via-focus-swap.md) records the reversal from the original clipboard-only default in its "Reversal from the original clipboard-only default" section.)

**Auto-Paste** is the opt-in path for an explicit destination: when a **Target Window** is armed, a Transcription Session delivers its text to that specific window instance instead of the currently focused window. Arming records a specific window instance as the Target Window; that binding is stored in `/tmp/stt_target_window_state.json`, so it persists across service restarts until you disarm it or a delivery detects the window is gone.

With a Target Window armed, delivery runs in this order. The ordering and failure behaviour below are covered by automated tests using fake KWin/`qdbus6`/`xdotool` runners; every step that depends on live KWin or `xdotool` effects is marked as awaiting real-desktop verification (see [Verification status](#verification-status)).

1. The transcript is copied to the clipboard first, regardless of `COPY_TO_CLIPBOARD` and before any focus change, and is not cleared afterwards, so the transcript remains in the clipboard on success and on every failure path; a clipboard-copy failure is logged and does not abort delivery. The ordering and clipboard retention are covered by automated tests.
2. The currently focused window and its virtual desktop are recorded through a KWin query script (if this capture fails, Auto-Paste aborts before typing). **Live KWin query awaits real-desktop verification**; script generation and result parsing are covered by automated tests with fake `qdbus6`/KWin runners.
3. The Target Window is activated via KWin scripting: a minimized Target Window is unminimized, the session switches to the Target Window's virtual desktop when it is on another virtual desktop (unless it is on all desktops), and the Target Window is made the active window. **Live activation — including minimized windows and windows on other virtual desktops — awaits real-desktop verification**; the generated KWin script and activation-result handling are covered by automated tests with fake KWin/`qdbus6` runners.
4. KWin is asked whether the Target Window still exists. If it does, the transcript is typed with `xdotool type` (plain text, no trailing space) at the current keyboard focus, which activation is intended to have moved to the Target Window; if KWin reports the Target Window gone, the binding is cleared and nothing is typed. **Live liveness query and `xdotool` injection await real-desktop verification**; the pre-typing liveness ordering, plain-text command, and no-typing-on-gone behaviour are covered by automated tests with fake runners.
5. KWin is asked again whether the Target Window still exists after typing. Return is sent with `xdotool key Return` only after a clean, complete, non-empty type into a still-open Target Window: the `xdotool type` call must finish successfully within the typing timeout for non-empty text, and the post-typing liveness check must confirm the Target Window still exists. If typing fails, the Target Window is gone, or the liveness check errors, Return is not sent, and the transcript remains in the clipboard. **Live `xdotool key Return` injection awaits real-desktop verification**; the Return-only-after-clean-type ordering, the no-Return-on-failure path, and the post-typing target-gone path are covered by automated tests with fake runners.
6. The previously focused window and virtual desktop are restored via a KWin restore script, on both success and failure paths when focus was captured (if focus capture itself failed, activation is aborted and there is nothing to restore). **Live focus restoration awaits real-desktop verification**; restore-script generation and restore ordering are covered by automated tests with fake KWin/`qdbus6` runners.

If the Target Window no longer exists — detected at activation time, by the pre-typing liveness check, by the post-typing liveness check, or while diagnosing a Return failure — the binding is cleared automatically, the previous focus is restored when it was captured, and Return is not sent; the transcript remains in the clipboard. If the Target Window vanished after typing, some or all of the text may already have been injected before the loss was detected.

Failures are logged distinctly: `Target gone` (closed/missing Target Window), `Focus swap failed` (activation, focus capture, liveness-query error, or restore problem), and `Injection failed` (typing failure or Return failure against a still-live Target Window). A Return failure is diagnosed by querying KWin again: if the Target Window is gone, it is logged as `Target gone` and the binding is cleared; if it is still live, it is logged as `Injection failed` and the binding is kept; if that query itself errors, both `Focus swap failed` and `Injection failed` are logged and the binding is kept.

On any other failure — missing KWin/`qdbus6`, failed activation or focus capture, a liveness-query error, or a typing/Return failure while the Target Window still exists — the binding is kept, the previous focus is restored when it was captured, Return is never sent after failed typing, no focused-window fallback is attempted, and delivery stays clipboard-only for that session: the transcript remains in the clipboard, and any text already typed before the failure is not undone. An unexpected error while reading the Target Window state is caught and also falls back to clipboard-only delivery without a focus change. A Target Window that closes is not cleared by a background watcher; the binding is cleared the next time a non-empty delivery checks and finds it gone.

### Arming and disarming a Target Window

Arming/disarming a Target Window is a separate, explicit action from a normal push-to-talk Transcription Session — it is not something that happens implicitly just by focusing a window and speaking. Without an armed Target Window, sessions use the default focused-window typing described above.

Press **Alt + your existing trigger key** (the **Target Window toggle**) to arm or disarm Auto-Paste:

- While Auto-Paste is disarmed, this opens KWin's native window picker. Choosing a window arms Auto-Paste on that exact window instance. Cancelling the picker (or a picker failure) leaves Auto-Paste disarmed.
- While Auto-Paste is armed, pressing the same combination again disarms Auto-Paste back to normal focused-window typing without opening the picker.
- The binding persists across service restarts until you disarm it or a delivery clears it because the Target Window is gone.

input-remapper maps this combination to its own dedicated key code (`KEY_F18`), separate from the plain (`F16`) and secondary-language (`F17`) triggers, so Alt never reaches the focused window. The Key Listener handles the toggle on a background thread so opening the picker never blocks recording or typing. See [Configure input-remapper](#configure-input-remapper) for the mapping setup.

Arming a Target Window requires **KDE Plasma/KWin**, as described in [ADR 0003](docs/adr/0003-auto-paste-via-focus-swap.md): the Target Window toggle opens KWin's native window picker via `qdbus6` and KWin's D-Bus interface (`org.kde.KWin`), and Auto-Paste uses KWin's scripting D-Bus API (also via `qdbus6`) to capture, activate, probe, and restore windows. On non-KDE desktops (including plain Ubuntu 24.04 LTS and Kali), or a KDE system without the `qdbus6` binary, the toggle arms nothing: the `qdbus6`/KWin call fails, the failure is caught and logged, there is no crash, and sessions keep the default focused-window typing.

### Verification status

The automated tests cover the toggle/persistence logic, KWin script generation and result parsing, delivery ordering, failure fallbacks, and default focused-window typing, but they use fake KWin/`qdbus6`/`xdotool` runners. They do not execute the generated KWin scripts or `xdotool` in a live KWin session, so steps 2–6 above are verified only at that mocked level. Real-desktop behaviour — the interactive window picker, KWin scripting API calls, unminimizing and switching to another virtual desktop during activation, the liveness queries, `xdotool` injection into the Target Window including Return, and focus restoration — is awaiting real-desktop verification rather than established as shipped fact, and still requires manual confirmation on a real KDE Plasma desktop. In particular, the tests use fake window identifiers, so the real match between the window UUID returned by KWin's picker and the identifier exposed by KWin scripting is unverified.

## Feed mode (live transcript events)

Push-to-talk, by default, types the transcript into the focused window and copies it to the clipboard when `COPY_TO_CLIPBOARD` is enabled; arming a Target Window switches that to Auto-Paste (see [Target Window / Auto-Paste](#target-window--auto-paste)). Feed mode is different again: it emits live transcript events as NDJSON and never types or touches the clipboard. Use it to feed a transcript somewhere else — for example pi's live grill feed.

```bash
python3 scripts/stt_feed.py                          # events to stdout
python3 scripts/stt_feed.py --out feed.ndjson        # events to a file
python3 scripts/stt_feed.py --stream-to '<command>'  # events into a process
```

One long-running Deepgram stream is started and stopped explicitly (Ctrl-C or
`SIGTERM`), and each final segment is written as one JSON object per line
(NDJSON).

The wire contract — the `line` / `ping` / `bye` Feed Event shapes, the `bye`
reasons (`user`, `input-ended`, `error`), the ordering guarantees and the Feed
Sink behaviour — is pinned in
[ADR 0002](docs/adr/0002-feed-event-contract.md). Read it before writing a
consumer.

Feed mode never types and never writes the clipboard. The recording indicator
stays visible for the whole session and is hidden on stop. The key listener and
`F16`/`F17` push-to-talk are untouched — you can run both.

Exit codes: `0` on a clean stop, `1` if the stream failed or the downstream
command ended non-zero.

To check live segment delivery without a microphone or the key listener, stream
a recorded WAV and watch the segments print as they finalise:

```bash
python3 scripts/deepgram_wav_check.py recording.wav        # real time
python3 scripts/deepgram_wav_check.py recording.wav --speed 4
```

## Start automatically on boot

Run the deployment script to install and enable both systemd **user** services:

```bash
chmod +x deploy/deploy-services.sh
./deploy/deploy-services.sh
```

This creates and starts two user services:

- `stt-server` — the speech-to-text server
- `stt-keylistener` — the key listener (uses `input` group for evdev access; see prerequisites)

**Prerequisite:** your user must be in the `input` group for evdev access:

```bash
sudo usermod -a -G input $USER
# Then log out and back in for the group to take effect.
```

The deploy script is idempotent — safe to re-run after pulling updates or changing paths.

Check status:

```bash
systemctl --user status stt-server
systemctl --user status stt-keylistener
```

Follow logs:

```bash
journalctl --user -u stt-server -f
journalctl --user -u stt-keylistener -f
```

## Logs

The scripts write logs to `/tmp/stt_server.log`, `/tmp/stt_coordinator.log`, and `/tmp/stt_key_listener.log`. These are useful when checking whether the workflow is running correctly or when tuning performance.

## Troubleshooting

### Modifier keys get stuck after typing

The client automatically releases all modifier keys (Ctrl, Alt, Shift, Super, Meta) after every typing operation. If keys still get stuck, run:

```bash
xdotool keyup Control_L Control_R Alt_L Alt_R Shift_L Shift_R Super_L Super_R Meta_L Meta_R
```

### XWayland input permission prompt

On KDE Plasma Wayland, xdotool may trigger a permission dialog. Set
`XwaylandEisNoPrompt=true` in `~/.config/kwinrc` under the `[Xwayland]`
section, then reload KWin (or log out and back in):

```bash
qdbus6 org.kde.KWin /KWin org.kde.KWin.reconfigure
```

### Indicator shows no spectrogram

Ensure `sounddevice` is installed in the project's virtual environment:

```bash
~/venv/bin/pip install sounddevice
```

### Key press not detected

- Verify input-remapper preset is loaded and autoload is enabled.
- Check that the `origin_hash` in the input-remapper preset matches the
  current keyboard (run input-remapper GUI to regenerate if needed).
- Verify the key listener is running: `systemctl --user status stt-keylistener`.

## Testing

A pytest suite covers the server, coordinator, key listener, feed mode, and supporting modules (212 tests).

```bash
pip install pytest
python3 -m pytest tests/ -v
```

### What's tested

| Module | Coverage |
|---|---|
| `speech_to_text_server.py` | Audio loading (mono/stereo/missing), model selection, request handling, socket JSON I/O |
| `stt_coordinator.py` | Socket communication, X11/Wayland clipboard, xdotool typing, modifier key release, `--indicator-pid` flag |
| `key_listener.py` | Device discovery by name, environment setup (display, PulseAudio, XDG), script path derivation, subprocess calls |
| `deepgram_streaming_client.py` | Connect params/auth, audio feed, transcript accumulation, per-segment handler |
| `continuous_feed_session.py` | Feed lifecycle, `line`/`ping`/`bye` event order, heartbeat, failure naming, FIFO cleanup |
| `feed_events.py` / `feed_sink.py` | NDJSON encoding, stdout/file/process sinks, exit-status reporting |
| `stt_feed.py` | CLI wiring: `--out`, `--stream-to`, mutual exclusion, exit codes |
| `deepgram_wav_check.py` | WAV validation and live-segment printing |

### What's mocked

- `faster_whisper` (heavy ML dependency, not needed for logic tests)
- `evdev` input devices (requires real hardware and root)
- `xdotool` / `xclip` / `wl-copy` (requires a running X11/Wayland session)
- `arecord` (requires audio hardware)
- Deepgram's WebSocket (fake socket for streaming tests)

The recording indicator (`recording_indicator.py`) is not covered by automated tests — it requires a live audio device and a display. It is tested manually.
