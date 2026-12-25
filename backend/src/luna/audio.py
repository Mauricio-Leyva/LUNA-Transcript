"""Audio probing and decoding.

Everything goes through PyAV (bundled with faster-whisper), so LUNA does not
depend on an external ``ffmpeg`` binary: no PATH surprises, same behaviour on
Windows, Linux and inside Docker.
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

TARGET_SAMPLE_RATE = 16000


class InvalidAudioError(ValueError):
    """The uploaded file is not a readable audio file."""


@dataclass(frozen=True)
class AudioInfo:
    duration: float
    format_name: str
    codec: str
    sample_rate: int
    channels: int


def _av():
    import av  # imported lazily so CLI commands that do not decode stay fast

    return av


def probe_audio(path: Path) -> AudioInfo:
    """Read basic metadata and make sure the file contains decodable audio."""
    av = _av()
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise InvalidAudioError("El archivo no contiene ninguna pista de audio.")
            stream = container.streams.audio[0]
            duration = 0.0
            if container.duration:
                duration = container.duration / 1_000_000  # av.time_base is microseconds
            stream_duration = 0.0
            if stream.duration is not None and stream.time_base is not None:
                stream_duration = float(stream.duration * stream.time_base)
            duration = max(duration, stream_duration, 0.0)
            return AudioInfo(
                duration=round(duration, 3),
                format_name=(container.format.name or "unknown").split(",")[0],
                codec=stream.codec_context.name or "unknown",
                sample_rate=int(stream.codec_context.sample_rate or 0),
                channels=int(stream.codec_context.channels or 0),
            )
    except InvalidAudioError:
        raise
    except Exception as exc:  # PyAV raises different error types depending on the failure
        raise InvalidAudioError(
            "No se pudo leer el archivo como audio. Comprueba que no esté dañado o usa otro formato."
        ) from exc


def decode_pcm16k(path: Path) -> np.ndarray:
    """Decode any supported file to mono 16-bit PCM at 16 kHz."""
    av = _av()
    resampler = av.AudioResampler(format="s16", layout="mono", rate=TARGET_SAMPLE_RATE)
    chunks: list[np.ndarray] = []
    try:
        with av.open(str(path)) as container:
            if not container.streams.audio:
                raise InvalidAudioError("El archivo no contiene ninguna pista de audio.")
            stream = container.streams.audio[0]
            stream.codec_context.thread_type = "AUTO"
            for frame in container.decode(stream):
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1).astype(np.int16, copy=False))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1).astype(np.int16, copy=False))
    except InvalidAudioError:
        raise
    except Exception as exc:
        raise InvalidAudioError("No se pudo decodificar el audio del archivo.") from exc
    if not chunks:
        return np.zeros(0, dtype=np.int16)
    return np.concatenate(chunks)


def write_wav(path: Path, pcm: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> None:
    """Write mono int16 PCM to a canonical RIFF/WAVE file."""
    data = np.ascontiguousarray(pcm, dtype=np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(data.tobytes())


def wav_bytes(pcm: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Same as :func:`write_wav` but returns the bytes (for in-memory uploads)."""
    data = np.ascontiguousarray(pcm, dtype=np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(data.tobytes())
    return buffer.getvalue()


def read_wav_int16(path: Path) -> np.ndarray:
    """Read a mono 16-bit PCM WAV file into a numpy array."""
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("Se esperaba un WAV mono de 16 bits.")
        frames = wav.readframes(wav.getnframes())
    return np.frombuffer(frames, dtype=np.int16).copy()
