from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from luna.audio import (
    TARGET_SAMPLE_RATE,
    InvalidAudioError,
    decode_pcm16k,
    probe_audio,
    read_wav_int16,
    wav_bytes,
    write_wav,
)

from .conftest import make_wav_bytes


def test_probe_and_decode_16k_wav(tmp_path: Path):
    path = tmp_path / "tono.wav"
    path.write_bytes(make_wav_bytes(seconds=2.0, sample_rate=16000, freq=440))
    info = probe_audio(path)
    assert info.duration == pytest.approx(2.0, abs=0.01)
    assert info.sample_rate == 16000
    assert info.channels == 1
    assert "wav" in info.format_name
    pcm = decode_pcm16k(path)
    assert pcm.dtype == np.int16
    assert len(pcm) == TARGET_SAMPLE_RATE * 2
    assert np.abs(pcm.astype(np.int32)).max() > 1000


def test_decode_resamples_to_16k_mono(tmp_path: Path):
    path = tmp_path / "estereo_44k.wav"
    path.write_bytes(make_wav_bytes(seconds=1.0, sample_rate=44100))
    pcm = decode_pcm16k(path)
    assert len(pcm) == pytest.approx(TARGET_SAMPLE_RATE, abs=64)


def test_wav_helpers_roundtrip(tmp_path: Path):
    pcm = np.array([0, 100, -100, 32767, -32768], dtype=np.int16)
    path = tmp_path / "x.wav"
    write_wav(path, pcm)
    assert np.array_equal(read_wav_int16(path), pcm)
    data = wav_bytes(pcm)
    other = tmp_path / "y.wav"
    other.write_bytes(data)
    info = probe_audio(other)
    assert info.sample_rate == TARGET_SAMPLE_RATE
    assert info.duration == pytest.approx(5 / TARGET_SAMPLE_RATE, abs=0.001)


def test_invalid_audio_raises(tmp_path: Path):
    path = tmp_path / "texto.wav"
    path.write_text("esto no es audio", encoding="utf-8")
    with pytest.raises(InvalidAudioError):
        probe_audio(path)
    with pytest.raises(InvalidAudioError):
        decode_pcm16k(path)


def test_missing_file_raises():
    with pytest.raises(InvalidAudioError):
        probe_audio(Path("no-existe-12345.wav"))
