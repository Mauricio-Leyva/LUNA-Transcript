"""faster-whisper engine (CTranslate2): CPU int8 and NVIDIA CUDA."""

from __future__ import annotations

import gc
import logging
import os
from pathlib import Path
from typing import Any

import numpy as np

from ..audio import TARGET_SAMPLE_RATE, InvalidAudioError, decode_pcm16k
from ..config import Settings
from .base import (
    BaseEngine,
    Callbacks,
    EngineError,
    EngineStatus,
    JobCancelled,
    SegmentData,
    Task,
    TranscriptionResult,
)

# huggingface_hub prints a long warning on Windows about symlinks not being
# available; the download still works, so keep the logs clean.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

log = logging.getLogger(__name__)


class FasterWhisperEngine(BaseEngine):
    id = "faster-whisper"
    name = "faster-whisper"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any = None
        self._model_key: tuple[str, str, str] | None = None
        self._device_label = "CPU"

    # ---- capabilities -------------------------------------------------------

    @property
    def device_label(self) -> str:
        return self._device_label

    @property
    def cpu_threads(self) -> int:
        configured = self.settings.cpu_threads
        if configured > 0:
            return configured
        logical = os.cpu_count() or 4
        return max(1, logical // 2)

    def _device_and_compute(self) -> tuple[str, str]:
        device = self.settings.faster_whisper_device
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        compute = self.settings.faster_whisper_compute
        if compute == "auto":
            compute = "float16" if device == "cuda" else "int8"
        return device, compute

    def probe(self) -> EngineStatus:
        try:
            import ctranslate2  # noqa: F401
            import faster_whisper  # noqa: F401
        except Exception as exc:  # pragma: no cover - depends on installation
            return EngineStatus(
                id=self.id,
                name=self.name,
                available=False,
                device_kind="CPU",
                device_label="No disponible",
                detail="faster-whisper",
                error=f"No se pudo importar faster-whisper: {exc}",
            )
        device, compute = self._device_and_compute()
        threads = self.cpu_threads
        if device == "cuda":
            self._device_label = f"GPU · CUDA · {compute}"
            return EngineStatus(
                id=self.id,
                name=self.name,
                available=True,
                device_kind="GPU",
                device_label=self._device_label,
                detail=f"NVIDIA CUDA · {compute}",
            )
        self._device_label = f"CPU · {compute} · {threads} hilos"
        return EngineStatus(
            id=self.id,
            name=self.name,
            available=True,
            device_kind="CPU",
            device_label=self._device_label,
            detail=f"CTranslate2 {compute} · {threads} hilos",
        )

    # ---- model lifecycle ----------------------------------------------------

    def _release_model(self) -> None:
        if self._model is not None:
            self._model = None
            self._model_key = None
            gc.collect()

    def prepare(self, model: str, on_status=None) -> None:
        device, compute = self._device_and_compute()
        key = (model, device, compute)
        if self._model is not None and self._model_key == key:
            return
        self._release_model()
        if on_status:
            on_status(f"Cargando modelo «{model}» con faster-whisper ({device.upper()}, {compute})…")
        try:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                model,
                device=device,
                compute_type=compute,
                cpu_threads=self.cpu_threads,
                download_root=str(self.settings.faster_whisper_models_dir),
            )
            self._model_key = key
        except Exception as exc:
            self._model = None
            self._model_key = None
            raise EngineError(f"No se pudo cargar el modelo «{model}» con faster-whisper: {exc}") from exc
        if device == "cuda":
            self._device_label = f"GPU · CUDA · {compute}"
        else:
            self._device_label = f"CPU · {compute} · {self.cpu_threads} hilos"
        log.info("faster-whisper: modelo %s listo (%s, %s)", model, device, compute)

    def prepare_audio(self, audio_path: Path, work_dir: Path) -> np.ndarray:
        # Decode once ourselves (PyAV resampler -> mono 16 kHz float32). Passing
        # the array to faster-whisper avoids decoding twice and sidesteps
        # version-specific PyAV quirks in faster-whisper's own file loader.
        try:
            pcm = decode_pcm16k(audio_path)
        except InvalidAudioError as exc:
            raise EngineError(str(exc)) from exc
        return pcm.astype(np.float32) / 32768.0

    # ---- inference ----------------------------------------------------------

    def transcribe(
        self,
        prepared_audio: Any,
        *,
        task: Task,
        language: str | None,
        model: str,
        cb: Callbacks,
    ) -> TranscriptionResult:
        if self._model is None or (self._model_key is not None and self._model_key[0] != model):
            raise EngineError("El modelo de faster-whisper no está cargado.")
        kwargs: dict[str, Any] = {
            "language": language,
            "task": task,
            "beam_size": max(1, self.settings.beam_size),
            "vad_filter": self.settings.vad,
            "word_timestamps": False,
            "condition_on_previous_text": True,
        }
        audio = prepared_audio if isinstance(prepared_audio, np.ndarray) else str(prepared_audio)
        try:
            segments_iter, info = self._model.transcribe(audio, **kwargs)
        except Exception as exc:
            raise EngineError(f"faster-whisper no pudo iniciar la transcripción: {exc}") from exc

        duration = float(getattr(info, "duration", 0.0) or 0.0)
        if duration <= 0 and isinstance(prepared_audio, np.ndarray):
            duration = len(prepared_audio) / TARGET_SAMPLE_RATE
        duration = duration or None
        detected = getattr(info, "language", None) or language or "en"
        probability = getattr(info, "language_probability", None)
        if language:
            # Forced language (or the source language passed to the translate pass).
            detected = language
        segments: list[SegmentData] = []
        try:
            for seg in segments_iter:
                if cb.is_cancelled():
                    raise JobCancelled()
                text = (seg.text or "").strip()
                if not text:
                    continue
                item = SegmentData(start=float(seg.start), end=float(seg.end), text=text)
                segments.append(item)
                cb.on_segment(item)
                if duration:
                    cb.on_progress(min(1.0, max(0.0, float(seg.end) / duration)))
        except JobCancelled:
            raise
        except Exception as exc:
            if cb.is_cancelled():
                raise JobCancelled() from exc
            raise EngineError(f"Error durante la transcripción con faster-whisper: {exc}") from exc
        finally:
            close = getattr(segments_iter, "close", None)
            if callable(close):
                close()
        cb.on_progress(1.0)
        return TranscriptionResult(
            language=detected,
            language_probability=float(probability) if probability is not None else None,
            segments=segments,
            duration=duration,
        )

    def close(self) -> None:
        self._release_model()
