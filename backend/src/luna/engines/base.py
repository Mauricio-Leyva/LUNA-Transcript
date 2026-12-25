"""Common types shared by all transcription engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

Task = Literal["transcribe", "translate"]


class JobCancelled(Exception):
    """Raised by an engine when the job was cancelled while working."""


class EngineError(RuntimeError):
    """User-presentable engine failure."""


@dataclass(frozen=True)
class EngineStatus:
    id: str
    name: str
    available: bool
    device_kind: Literal["GPU", "CPU"]
    device_label: str
    detail: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "available": self.available,
            "device_kind": self.device_kind,
            "device_label": self.device_label,
            "detail": self.detail,
            "error": self.error,
        }


@dataclass
class SegmentData:
    start: float
    end: float
    text: str


@dataclass
class TranscriptionResult:
    language: str
    language_probability: float | None
    segments: list[SegmentData]
    duration: float | None = None


@dataclass
class Callbacks:
    """Callbacks invoked from the worker thread while a phase is running."""

    on_segment: Callable[[SegmentData], None]
    on_progress: Callable[[float | None], None]
    is_cancelled: Callable[[], bool]


class BaseEngine(ABC):
    id: str = ""
    name: str = ""

    @abstractmethod
    def probe(self) -> EngineStatus:
        """Return (and cache) availability and device information."""

    @property
    @abstractmethod
    def device_label(self) -> str:
        """Human readable device description, e.g. ``GPU · ROCm · RX 9060 XT``."""

    @abstractmethod
    def prepare(self, model: str, on_status: Callable[[str], None] | None = None) -> None:
        """Load the model (downloading it if needed) before transcription."""

    @abstractmethod
    def prepare_audio(self, audio_path: Path, work_dir: Path) -> Any:
        """Engine-specific preprocessing of the input file (called once per job)."""

    @abstractmethod
    def transcribe(
        self,
        prepared_audio: Any,
        *,
        task: Task,
        language: str | None,
        model: str,
        cb: Callbacks,
    ) -> TranscriptionResult:
        """Run one pass over the audio: ``transcribe`` or ``translate`` (to English)."""

    def interrupt(self) -> None:  # noqa: B027 - optional hook
        """Best-effort interruption of an in-flight request (used when cancelling)."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release resources (processes, memory)."""
