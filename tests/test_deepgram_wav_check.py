"""Tests for the standalone Deepgram WAV check (issue #8)."""

import sys
import wave

import pytest

sys.path.insert(0, "scripts")

import deepgram_wav_check as check


def _write_wav(path, rate=16000, channels=1, width=2, seconds=0.1):
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x01" * frames * channels)


class FakeClient:
    """Emits one final segment per two fed chunks, then one on stop."""

    def __init__(self, *args, **kwargs):
        self.on_segment = kwargs.get("on_segment")
        self.fed = 0
        self.stopped = False

    async def connect(self):
        pass

    async def feed_audio_async(self, chunk):
        self.fed += 1
        if self.fed % 2 == 0:
            self.on_segment(f"segment{self.fed}")

    async def stop_and_get_text(self):
        self.stopped = True
        return "joined text"


class TestReadPcm:
    def test_reads_valid_wav(self, tmp_path):
        path = tmp_path / "ok.wav"
        _write_wav(path)
        pcm = check.read_pcm(str(path))
        assert len(pcm) > 0

    @pytest.mark.parametrize("rate,channels,width,expected", [
        (44100, 1, 2, "sample rate"),
        (16000, 2, 2, "channels"),
        (16000, 1, 1, "8-bit"),
    ])
    def test_rejects_unusable_wav(self, tmp_path, rate, channels, width, expected):
        path = tmp_path / "bad.wav"
        _write_wav(path, rate=rate, channels=channels, width=width)
        with pytest.raises(ValueError, match=expected):
            check.read_pcm(str(path))


class TestStream:
    def test_segments_print_before_stream_stops(self, tmp_path, monkeypatch, capsys):
        """Segments are printed while streaming, before the final text."""
        path = tmp_path / "ok.wav"
        _write_wav(path, seconds=1.0)
        monkeypatch.setattr(check, "DeepgramStreamingClient", FakeClient)

        code = check.main([str(path), "--speed", "1000"])

        out = capsys.readouterr().out
        assert code == 0
        segment_lines = [
            line for line in out.splitlines() if line.startswith("[segment]")
        ]
        assert segment_lines, out
        # Every live segment precedes the post-stop summary.
        assert out.index("[segment]") < out.index("[final]")
        assert "[final] joined text" in out

    def test_bad_wav_exits_2(self, tmp_path, capsys):
        path = tmp_path / "bad.wav"
        _write_wav(path, rate=44100)
        assert check.main([str(path)]) == 2
        assert "error:" in capsys.readouterr().err

    def test_missing_file_exits_2(self, tmp_path, capsys):
        assert check.main([str(tmp_path / "nope.wav")]) == 2
        assert "no such file" in capsys.readouterr().err

    def test_deepgram_failure_exits_1(self, tmp_path, monkeypatch, capsys):
        path = tmp_path / "ok.wav"
        _write_wav(path)

        class Boom(FakeClient):
            async def connect(self):
                raise ConnectionError("Failed to connect to Deepgram: nope")

        monkeypatch.setattr(check, "DeepgramStreamingClient", Boom)
        assert check.main([str(path)]) == 1
        assert "Deepgram failed" in capsys.readouterr().err
