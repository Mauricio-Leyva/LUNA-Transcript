from __future__ import annotations

import io
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from luna.config import Settings
from luna.engines.base import (
    BaseEngine,
    Callbacks,
    EngineError,
    EngineStatus,
    JobCancelled,
    SegmentData,
    Task,
    TranscriptionResult,
)
from luna.main import create_app

SR = 16000


def make_wav_bytes(
    seconds: float = 2.0, sample_rate: int = 16000, freq: float = 220.0, silence: bool = False
) -> bytes:
    """Mono 16-bit PCM WAV with a sine tone (or silence) for tests."""
    t = np.arange(int(seconds * sample_rate)) / sample_rate
    data = np.zeros_like(t) if silence else 0.3 * np.sin(2 * np.pi * freq * t)
    pcm = (data * 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()


class FakeEngine(BaseEngine):
    """Deterministic in-memory engine used by the API tests."""

    def __init__(
        self,
        engine_id: str = "faster-whisper",
        device_kind: str = "CPU",
        device_label: str = "CPU · fake int8",
        language: str = "es",
        segments: list[SegmentData] | None = None,
        delay: float = 0.0,
        fail_with: str | None = None,
        fail_prepare: bool = False,
    ) -> None:
        self.id = engine_id
        self.name = f"fake-{engine_id}"
        self.device_kind = device_kind
        self._device_label = device_label
        self.language = language
        self.segments = segments or [
            SegmentData(0.0, 1.0, "Hola mundo."),
            SegmentData(1.0, 2.0, "Segunda frase de prueba."),
        ]
        self.delay = delay
        self.fail_with = fail_with
        self.fail_prepare = fail_prepare
        self.prepared_model: str | None = None
        self.calls: list[Task] = []

    @property
    def device_label(self) -> str:
        return self._device_label

    def probe(self) -> EngineStatus:
        return EngineStatus(
            id=self.id,
            name=self.name,
            available=True,
            device_kind=self.device_kind,  # type: ignore[arg-type]
            device_label=self._device_label,
            detail="fake engine",
        )

    def prepare(self, model: str, on_status=None) -> None:
        if self.fail_prepare:
            raise EngineError("Fallo simulado al cargar el modelo.")
        self.prepared_model = model

    def prepare_audio(self, audio_path: Path, work_dir: Path) -> Path:
        return audio_path

    def transcribe(
        self,
        prepared_audio: Any,
        *,
        task: Task,
        language: str | None,
        model: str,
        cb: Callbacks,
    ) -> TranscriptionResult:
        self.calls.append(task)
        if self.fail_with:
            raise EngineError(self.fail_with)
        if task == "translate":
            segments = [SegmentData(0.0, 1.0, "Hello world."), SegmentData(1.0, 2.0, "Second test sentence.")]
        else:
            segments = self.segments
        for index, segment in enumerate(segments):
            if cb.is_cancelled():
                raise JobCancelled()
            if self.delay:
                time.sleep(self.delay)
            if cb.is_cancelled():
                raise JobCancelled()
            cb.on_segment(segment)
            cb.on_progress((index + 1) / len(segments))
        detected = language or self.language
        return TranscriptionResult(
            language=detected,
            language_probability=0.97 if task == "transcribe" else None,
            segments=segments,
            duration=2.0,
        )


class FakeEngineManager:
    """Drop-in replacement for EngineManager in API tests."""

    def __init__(self, engines: list[FakeEngine], default: str | None = None) -> None:
        self._engines = {engine.id: engine for engine in engines}
        if default is None and engines:
            default = engines[0].id
        self._default = default

    def engine_ids(self) -> list[str]:
        return list(self._engines)

    def get(self, engine_id: str) -> FakeEngine | None:
        return self._engines.get(engine_id)

    def probe_all(self) -> dict[str, EngineStatus]:
        return {engine_id: engine.probe() for engine_id, engine in self._engines.items()}

    @property
    def default_engine_id(self) -> str | None:
        return self._default if self._default in self._engines else None

    def resolve(self, preference: str | None) -> FakeEngine:
        engine_id = self._default if preference in (None, "auto") else preference
        if engine_id is None or engine_id not in self._engines:
            raise EngineError(f"El motor «{preference}» no está disponible.")
        return self._engines[engine_id]

    def system_info(self) -> dict[str, Any]:
        statuses = self.probe_all()
        default = self.default_engine_id
        engines = []
        for engine_id, status in statuses.items():
            data = status.to_dict()
            data["is_default"] = engine_id == default
            engines.append(data)
        engines.sort(key=lambda e: (0 if e["is_default"] else 1, 0 if e["device_kind"] == "GPU" else 1))
        return {"engines": engines, "default_engine": default}

    def interrupt(self, engine_id: str) -> None:
        return None

    def close(self) -> None:
        return None


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        frontend_dir=tmp_path / "no-frontend",
        max_upload_mb=5,
        max_duration_minutes=10,
        max_queue=5,
        engine="auto",
        model="small",
        vad=False,
        beam_size=5,
    )
    s.ensure_dirs()
    return s


@pytest.fixture
def fake_engines() -> FakeEngineManager:
    return FakeEngineManager(
        [
            FakeEngine("faster-whisper", "CPU", "CPU · fake int8"),
            FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm"),
        ],
        default="whisper-cpp",
    )


@pytest.fixture
def client(settings: Settings, fake_engines: FakeEngineManager):
    app = create_app(settings)
    app.state.engines = fake_engines
    with TestClient(app) as test_client:
        yield test_client


def upload(
    client: TestClient,
    data: bytes = b"",
    filename: str = "prueba.wav",
    content_type: str = "audio/wav",
    **form: Any,
):
    payload = data or make_wav_bytes()
    files = {"file": (filename, payload, content_type)}
    return client.post("/api/jobs", files=files, data={key: str(value) for key, value in form.items()})


def wait_for_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()
        if last["status"] in ("done", "error", "cancelled"):
            return last
        time.sleep(0.03)
    raise AssertionError(f"El trabajo {job_id} no terminó a tiempo: {last}")
