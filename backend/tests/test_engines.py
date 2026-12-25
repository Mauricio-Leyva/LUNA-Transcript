from __future__ import annotations

import types
from pathlib import Path

import numpy as np
import pytest

from luna.cli import main as cli_main
from luna.config import Settings
from luna.engines.base import Callbacks, EngineError, EngineStatus, JobCancelled, SegmentData
from luna.engines.faster_whisper import FasterWhisperEngine
from luna.engines.manager import EngineManager
from luna.engines.whisper_cpp import WhisperCppEngine, _PreparedAudio

from .conftest import FakeEngine, make_wav_bytes


def make_settings(tmp_path: Path, **overrides) -> Settings:
    options = {
        "data_dir": tmp_path / "data",
        "frontend_dir": tmp_path / "no-frontend",
        "faster_whisper_device": "cpu",
        "vad": False,
        "whisper_server": str(tmp_path / "missing-whisper-server.exe"),
    }
    options.update(overrides)
    settings = Settings(**options)
    settings.ensure_dirs()
    return settings


# ---- EngineManager ----------------------------------------------------------


def test_manager_prefers_gpu_engine_by_default(tmp_path: Path):
    settings = make_settings(tmp_path)
    manager = EngineManager(settings)
    gpu = FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm")
    cpu = FakeEngine("faster-whisper", "CPU", "CPU · fake int8")
    manager._engines = {"faster-whisper": cpu, "whisper-cpp": gpu}
    info = manager.system_info()
    assert info["default_engine"] == "whisper-cpp"
    assert info["engines"][0]["id"] == "whisper-cpp"
    assert info["engines"][0]["is_default"] is True
    assert manager.resolve("auto") is gpu
    assert manager.resolve("faster-whisper") is cpu
    assert manager.resolve(None) is gpu


def test_manager_respects_configured_engine_and_falls_back(tmp_path: Path):
    settings = make_settings(tmp_path, engine="faster-whisper")
    manager = EngineManager(settings)
    gpu = FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm")
    cpu = FakeEngine("faster-whisper", "CPU", "CPU · fake int8")
    manager._engines = {"faster-whisper": cpu, "whisper-cpp": gpu}
    assert manager.default_engine_id == "faster-whisper"

    # If the preferred engine is unavailable, auto falls back to the other one.
    manager._statuses = {
        "faster-whisper": EngineStatus("faster-whisper", "fake", False, "CPU", "off", error="apagado"),
        "whisper-cpp": gpu.probe(),
    }
    manager._default_id = manager._pick_default(manager._statuses)
    assert manager.default_engine_id == "whisper-cpp"
    assert manager.resolve("auto") is gpu
    with pytest.raises(EngineError, match="apagado"):
        manager.resolve("faster-whisper")
    with pytest.raises(EngineError, match="desconocido"):
        manager.resolve("otro")


def test_manager_without_available_engines(tmp_path: Path):
    settings = make_settings(tmp_path)
    manager = EngineManager(settings)
    off = EngineStatus("faster-whisper", "fake", False, "CPU", "off", error="nada")
    manager._statuses = {"faster-whisper": off, "whisper-cpp": off}
    manager._default_id = manager._pick_default(manager._statuses)
    assert manager.default_engine_id is None
    assert manager.system_info()["default_engine"] is None
    with pytest.raises(EngineError, match="No hay ningún motor"):
        manager.resolve("auto")


# ---- FasterWhisperEngine ----------------------------------------------------


def test_faster_whisper_device_and_threads(tmp_path: Path):
    settings = make_settings(tmp_path, cpu_threads=3)
    engine = FasterWhisperEngine(settings)
    assert engine.cpu_threads == 3
    assert engine._device_and_compute() == ("cpu", "int8")

    settings2 = make_settings(tmp_path, cpu_threads=0, faster_whisper_compute="float32")
    engine2 = FasterWhisperEngine(settings2)
    assert engine2.cpu_threads >= 1
    assert engine2._device_and_compute() == ("cpu", "float32")


def test_faster_whisper_probe_reports_cpu(tmp_path: Path):
    engine = FasterWhisperEngine(make_settings(tmp_path))
    status = engine.probe()
    assert status.available is True
    assert status.device_kind == "CPU"
    assert "int8" in status.device_label
    assert engine.device_label == status.device_label


class _FakeInfo:
    def __init__(self, language="es", probability=0.9, duration=4.0):
        self.language = language
        self.language_probability = probability
        self.duration = duration


class _FakeSeg:
    def __init__(self, start, end, text):
        self.start = start
        self.end = end
        self.text = text


class _FakeWhisperModel:
    def __init__(self, segments, info):
        self._segments = segments
        self._info = info
        self.calls: list[dict] = []
        self.closed = False

    def transcribe(self, audio, **kwargs):
        self.calls.append({"audio": audio, **kwargs})
        return self._iter(), self._info

    def _iter(self):
        try:
            yield from self._segments
        finally:
            self.closed = True


def test_faster_whisper_transcribe_streams_segments_and_progress(tmp_path: Path):
    engine = FasterWhisperEngine(make_settings(tmp_path))
    fake_model = _FakeWhisperModel(
        [_FakeSeg(0.0, 2.0, " Hola "), _FakeSeg(2.0, 4.0, "mundo"), _FakeSeg(4.0, 4.0, "  ")],
        _FakeInfo(language="es", probability=0.93, duration=4.0),
    )
    engine._model = fake_model
    engine._model_key = ("small", "cpu", "int8")

    seen: list[SegmentData] = []
    progress: list[float | None] = []
    cb = Callbacks(on_segment=seen.append, on_progress=progress.append, is_cancelled=lambda: False)
    audio = np.zeros(16000, dtype=np.float32)
    result = engine.transcribe(audio, task="transcribe", language=None, model="small", cb=cb)

    assert [segment.text for segment in seen] == ["Hola", "mundo"]
    assert progress == [0.5, 1.0, 1.0]
    assert result.language == "es"
    assert result.language_probability == pytest.approx(0.93)
    assert result.duration == 4.0
    assert len(result.segments) == 2
    assert fake_model.closed is True
    call = fake_model.calls[0]
    assert call["task"] == "transcribe"
    assert call["language"] is None
    assert call["beam_size"] == 5
    assert call["vad_filter"] is False  # settings fixture disables VAD in tests
    assert call["audio"] is audio


def test_faster_whisper_forced_language_and_cancel(tmp_path: Path):
    engine = FasterWhisperEngine(make_settings(tmp_path))
    fake_model = _FakeWhisperModel(
        [_FakeSeg(0.0, 1.0, "one"), _FakeSeg(1.0, 2.0, "two")], _FakeInfo(language="en")
    )
    engine._model = fake_model
    engine._model_key = ("small", "cpu", "int8")
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return calls["n"] > 1  # cancel after the first segment

    cb = Callbacks(on_segment=lambda segment: None, on_progress=lambda ratio: None, is_cancelled=cancelled)
    with pytest.raises(JobCancelled):
        engine.transcribe(
            np.zeros(8, dtype=np.float32), task="transcribe", language="fr", model="small", cb=cb
        )
    assert fake_model.calls[0]["language"] == "fr"
    assert fake_model.closed is True

    # Wrong model loaded -> clear error
    with pytest.raises(EngineError, match="no está cargado"):
        engine.transcribe(
            np.zeros(8, dtype=np.float32), task="transcribe", language=None, model="large-v3", cb=cb
        )


def test_faster_whisper_prepare_releases_previous_model(tmp_path: Path, monkeypatch):
    engine = FasterWhisperEngine(make_settings(tmp_path))
    created: list[str] = []

    class _Builder:
        def __init__(self, name, **kwargs):
            created.append(name)
            self.name = name
            self.kwargs = kwargs

    fake_module = types.SimpleNamespace(WhisperModel=_Builder)
    monkeypatch.setitem(__import__("sys").modules, "faster_whisper", fake_module)

    engine.prepare("tiny")
    engine.prepare("tiny")  # cached, not rebuilt
    assert created == ["tiny"]
    engine.prepare("base")
    assert created == ["tiny", "base"]
    engine.close()
    assert engine._model is None


# ---- WhisperCppEngine -------------------------------------------------------


def test_whisper_cpp_unavailable_when_binary_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    engine = WhisperCppEngine(make_settings(tmp_path))
    status = engine.probe()
    assert status.available is False
    assert "LUNA_WHISPER_SERVER" in (status.error or "")
    with pytest.raises(EngineError):
        engine.prepare("small")


def test_whisper_cpp_model_paths(tmp_path: Path):
    engine = WhisperCppEngine(make_settings(tmp_path))
    assert engine.model_path("small").name == "ggml-small.bin"
    assert engine.model_path("large-v3-turbo").name == "ggml-large-v3-turbo-q5_0.bin"
    with pytest.raises(EngineError, match="no soportado"):
        engine.model_path("gigante")


def test_whisper_cpp_prepare_audio_single_and_multiple_chunks(tmp_path: Path):
    settings = make_settings(tmp_path, whisper_cpp_chunk_seconds=30.0)
    engine = WhisperCppEngine(settings)

    short = tmp_path / "short.wav"
    short.write_bytes(make_wav_bytes(seconds=4.0))
    prepared = engine.prepare_audio(short, tmp_path / "work-short")
    assert prepared.duration == pytest.approx(4.0, abs=0.01)
    assert len(prepared.chunks) == 1
    assert prepared.chunks[0].start_s == 0.0
    assert prepared.chunks[0].path.is_file()

    # 95 s of audio with a short silence around the 35-40 s mark -> cut at ~37 s.
    import wave

    sr = 16000
    t = np.arange(sr) / sr
    tone = (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    gap = np.zeros(sr * 5, dtype=np.int16)
    pcm = np.concatenate([tone] * 35 + [gap] + [tone] * 55)
    long_path = tmp_path / "long.wav"
    with wave.open(str(long_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes(pcm.tobytes())

    prepared_long = engine.prepare_audio(long_path, tmp_path / "work-long")
    assert len(prepared_long.chunks) >= 2
    starts = [round(chunk.start_s, 1) for chunk in prepared_long.chunks]
    assert starts[0] == 0.0
    # the first boundary lands inside the silent gap (35 s .. 40 s)
    assert 35.0 <= starts[1] <= 40.0
    for chunk in prepared_long.chunks:
        assert chunk.path.is_file()
        assert chunk.end_s > chunk.start_s


def test_whisper_cpp_transcribe_requires_running_server(tmp_path: Path):
    engine = WhisperCppEngine(make_settings(tmp_path))
    prepared = _PreparedAudio(chunks=[], duration=1.0)
    cb = Callbacks(
        on_segment=lambda segment: None, on_progress=lambda ratio: None, is_cancelled=lambda: False
    )
    with pytest.raises(EngineError, match="no está en ejecución"):
        engine.transcribe(prepared, task="transcribe", language=None, model="small", cb=cb)


def test_whisper_cpp_interrupt_is_safe_without_server(tmp_path: Path):
    engine = WhisperCppEngine(make_settings(tmp_path))
    engine.interrupt()
    engine.close()


# ---- CLI --------------------------------------------------------------------


def test_cli_version_and_parser(capsys):
    assert cli_main(["version"]) == 0
    assert capsys.readouterr().out.strip() == "2.0.0"
