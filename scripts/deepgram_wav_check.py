#!/usr/bin/env python3
"""Standalone check: stream a recorded WAV to Deepgram, print live segments.

Feeds a WAV file to Deepgram in real time so segments finalise *while the
stream is still open*, and prints each final transcript the moment it
arrives — before ``stop_and_get_text()`` is called.  That live delivery is
the behaviour issue #8 adds; without it, text only appears on stop.

Verifies the segment handler without the key listener, the indicator, or a
microphone::

    python3 scripts/deepgram_wav_check.py recording.wav
    python3 scripts/deepgram_wav_check.py recording.wav --speed 4

Exit codes: 0 on success, 1 on Deepgram failure, 2 on an unusable WAV.
"""

import argparse
import asyncio
import os
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deepgram_streaming_client import DeepgramStreamingClient  # noqa: E402

# Deepgram is configured for linear16 / 16 kHz / mono (see config.py).
EXPECTED_RATE = 16000
EXPECTED_CHANNELS = 1
EXPECTED_WIDTH = 2  # bytes per sample, 16-bit

CHUNK_MS = 100  # send 100 ms of audio per step


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Stream a WAV to Deepgram and print segments as they finalise."
    )
    parser.add_argument("audio_file", help="Path to a 16 kHz mono 16-bit WAV.")
    parser.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="Playback speed: 1.0 is real time (default), 4.0 is 4x faster.",
    )
    return parser.parse_args(argv)


def read_pcm(wav_path):
    """Return raw PCM bytes from *wav_path*, validating the format."""
    with wave.open(wav_path, "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        frames = wav.readframes(wav.getnframes())

    problems = []
    if rate != EXPECTED_RATE:
        problems.append(f"sample rate {rate} Hz (need {EXPECTED_RATE})")
    if channels != EXPECTED_CHANNELS:
        problems.append(f"{channels} channels (need {EXPECTED_CHANNELS})")
    if width != EXPECTED_WIDTH:
        problems.append(f"{width * 8}-bit samples (need 16-bit)")
    if problems:
        raise ValueError(
            "WAV is not Deepgram-ready: " + ", ".join(problems)
            + f". Convert with: ffmpeg -i in.wav -ar {EXPECTED_RATE} "
            f"-ac {EXPECTED_CHANNELS} -sample_fmt s16 -f wav out.wav"
        )
    return frames


async def stream(pcm, speed=1.0):
    """Feed *pcm* to Deepgram in real time, printing segments as they land."""
    client = DeepgramStreamingClient(
        on_segment=lambda text: print(f"[segment] {text}", flush=True),
    )
    await client.connect()

    chunk_bytes = EXPECTED_RATE * EXPECTED_WIDTH * CHUNK_MS // 1000
    step_seconds = (CHUNK_MS / 1000.0) / speed
    started = time.monotonic()
    fed = 0

    for offset in range(0, len(pcm), chunk_bytes):
        await client.feed_audio_async(pcm[offset:offset + chunk_bytes])
        fed += 1
        await asyncio.sleep(step_seconds)

    print(
        f"[stream] fed {fed} chunks of {CHUNK_MS} ms "
        f"({len(pcm) / (EXPECTED_RATE * EXPECTED_WIDTH):.1f}s audio) "
        f"in {time.monotonic() - started:.1f}s wall",
        file=sys.stderr,
        flush=True,
    )

    print("[stream] stopping now — any segments above arrived before this",
          file=sys.stderr, flush=True)
    text = await client.stop_and_get_text()
    return text


def main(argv=None):
    args = parse_args(argv)

    try:
        pcm = read_pcm(args.audio_file)
    except FileNotFoundError:
        print(f"error: no such file: {args.audio_file}", file=sys.stderr)
        return 2
    except (ValueError, wave.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        text = asyncio.run(stream(pcm, speed=args.speed))
    except (ConnectionError, ValueError) as exc:
        print(f"error: Deepgram failed: {exc}", file=sys.stderr)
        return 1

    print(f"[final] {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
