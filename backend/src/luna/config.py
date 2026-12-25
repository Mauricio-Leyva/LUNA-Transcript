"""Application settings, loaded from environment variables / .env (prefix ``LUNA_``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EngineId = Literal["whisper-cpp", "faster-whisper"]

#: Models exposed to the UI. The same identifiers are mapped to a concrete model
#: by each engine (faster-whisper repo name / whisper.cpp ggml file).
MODELS: list[dict[str, str]] = [
    {"id": "tiny", "label": "Tiny", "note": "El más rápido · ~75 MB"},
    {"id": "base", "label": "Base", "note": "Rápido · ~145 MB"},
    {"id": "small", "label": "Small", "note": "Equilibrado (por defecto) · ~480 MB"},
    {"id": "medium", "label": "Medium", "note": "Más preciso · ~1.5 GB"},
    {"id": "large-v3-turbo", "label": "Large v3 Turbo", "note": "Gran precisión y velocidad · ~1.6 GB"},
    {"id": "large-v3", "label": "Large v3", "note": "Máxima precisión · ~3 GB"},
]
SUPPORTED_MODELS: tuple[str, ...] = tuple(m["id"] for m in MODELS)

#: Container/audio formats accepted on upload. Validation is done by decoding the
#: file, not by trusting the extension or the browser-provided MIME type.
ALLOWED_EXTENSIONS: tuple[str, ...] = (
    "mp3",
    "m4a",
    "wav",
    "flac",
    "ogg",
    "oga",
    "opus",
    "webm",
    "aac",
    "mp4",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LUNA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "LUNA Transcript"
    #: Where the server listens. Keep 127.0.0.1 unless you put a reverse proxy in front.
    host: str = "127.0.0.1"
    port: int = 8000

    #: Data directory: SQLite DB, audio, models and scratch space live here.
    data_dir: Path = Path("data")
    #: Built frontend (Astro ``dist``). Served by FastAPI when it exists.
    frontend_dir: Path = Path("frontend/dist")

    #: Keep processed audio so the transcript can be replayed from history.
    #: Set to false to delete audio files as soon as a job finishes.
    keep_audio: bool = True
    max_upload_mb: int = 250
    max_duration_minutes: int = 240
    max_queue: int = 20

    # ---- engines -----------------------------------------------------------
    #: ``auto`` prefers a GPU-capable engine, then CPU.
    engine: Literal["auto", "whisper-cpp", "faster-whisper"] = "auto"
    #: Default model (see ``MODELS``).
    model: str = "small"
    beam_size: int = 5
    #: Silero VAD for faster-whisper (skips silence, reduces hallucinations).
    vad: bool = True
    #: CPU threads for inference. 0 = auto (half of the logical cores).
    cpu_threads: int = 0
    #: faster-whisper device: auto picks CUDA when available.
    faster_whisper_device: Literal["auto", "cpu", "cuda"] = "auto"
    #: CTranslate2 compute type. auto = int8 on CPU, float16 on CUDA.
    faster_whisper_compute: Literal["auto", "int8", "int8_float32", "int8_float16", "float16", "float32"] = (
        "auto"
    )
    #: Path to a whisper.cpp ``whisper-server`` binary. Empty = auto-discover.
    whisper_server: str | None = None
    #: Optional directory containing the ROCm runtime data (``rocblas/library``,
    #: ``hipblaslt/library``) for ROCm/HIP builds of whisper.cpp. Empty = auto-detect.
    rocm_runtime_dir: str | None = None
    #: Long audio is cut at silences into chunks of roughly this many seconds
    #: before being sent to whisper.cpp (allows progress reporting and keeps
    #: GPU memory usage flat).
    whisper_cpp_chunk_seconds: float = 180.0
    #: Maximum characters per segment returned by whisper.cpp.
    whisper_cpp_max_len: int = 140
    #: Read timeout (seconds) for a single whisper.cpp chunk.
    whisper_cpp_timeout: float = 3600.0

    log_level: str = "INFO"

    @field_validator("data_dir", "frontend_dir", mode="after")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "luna.db"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def faster_whisper_models_dir(self) -> Path:
        return self.models_dir / "faster-whisper"

    @property
    def whisper_cpp_models_dir(self) -> Path:
        return self.models_dir / "whisper-cpp"

    @property
    def bin_dir(self) -> Path:
        return self.data_dir / "bin"

    @property
    def default_model(self) -> str:
        return self.model if self.model in SUPPORTED_MODELS else "small"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def ensure_dirs(self) -> None:
        for directory in (
            self.data_dir,
            self.audio_dir,
            self.tmp_dir,
            self.models_dir,
            self.faster_whisper_models_dir,
            self.whisper_cpp_models_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
