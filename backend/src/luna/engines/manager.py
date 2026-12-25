"""Engine registry: probes available engines and resolves which one to use."""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..config import Settings
from .base import BaseEngine, EngineError, EngineStatus
from .faster_whisper import FasterWhisperEngine
from .whisper_cpp import WhisperCppEngine

log = logging.getLogger(__name__)


class EngineManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._engines: dict[str, BaseEngine] = {
            "whisper-cpp": WhisperCppEngine(settings),
            "faster-whisper": FasterWhisperEngine(settings),
        }
        self._lock = threading.Lock()
        self._statuses: dict[str, EngineStatus] | None = None
        self._default_id: str | None = None

    def engine_ids(self) -> list[str]:
        return list(self._engines)

    def get(self, engine_id: str) -> BaseEngine | None:
        return self._engines.get(engine_id)

    # ---- probing ------------------------------------------------------------

    def probe_all(self) -> dict[str, EngineStatus]:
        with self._lock:
            if self._statuses is None:
                statuses: dict[str, EngineStatus] = {}
                for engine_id, engine in self._engines.items():
                    try:
                        statuses[engine_id] = engine.probe()
                    except Exception as exc:  # pragma: no cover - defensive
                        statuses[engine_id] = EngineStatus(
                            id=engine_id,
                            name=engine.name,
                            available=False,
                            device_kind="CPU",
                            device_label="No disponible",
                            detail=engine.name,
                            error=str(exc),
                        )
                self._statuses = statuses
                self._default_id = self._pick_default(statuses)
            return self._statuses

    def _pick_default(self, statuses: dict[str, EngineStatus]) -> str | None:
        preferred = self.settings.engine
        if preferred != "auto":
            status = statuses.get(preferred)
            if status and status.available:
                return preferred
        available = [status for status in statuses.values() if status.available]
        if not available:
            return None
        # GPU first, whisper.cpp first on ties (it is the one that can drive AMD GPUs).
        available.sort(
            key=lambda status: (
                0 if status.device_kind == "GPU" else 1,
                0 if status.id == "whisper-cpp" else 1,
            )
        )
        return available[0].id

    def refresh(self) -> None:
        with self._lock:
            self._statuses = None
            self._default_id = None

    @property
    def default_engine_id(self) -> str | None:
        self.probe_all()
        return self._default_id

    def resolve(self, preference: str | None) -> BaseEngine:
        """Return the engine for a job preference (``auto`` or an engine id)."""
        statuses = self.probe_all()
        preference = preference or "auto"
        if preference == "auto":
            engine_id = self.default_engine_id
            if not engine_id:
                raise EngineError(
                    "No hay ningún motor de transcripción disponible. Instala faster-whisper o whisper.cpp."
                )
            return self._engines[engine_id]
        engine = self._engines.get(preference)
        if engine is None:
            raise EngineError(f"Motor desconocido: {preference}")
        status = statuses.get(preference)
        if status is None or not status.available:
            detail = f" {status.error}" if status and status.error else ""
            raise EngineError(f"El motor «{preference}» no está disponible.{detail}")
        return engine

    # ---- reporting ----------------------------------------------------------

    def system_info(self) -> dict[str, Any]:
        statuses = self.probe_all()
        default_id = self._default_id
        order = sorted(
            statuses,
            key=lambda engine_id: (
                0 if engine_id == default_id else 1,
                0 if statuses[engine_id].device_kind == "GPU" else 1,
                engine_id,
            ),
        )
        engines = []
        for engine_id in order:
            data = statuses[engine_id].to_dict()
            data["is_default"] = engine_id == default_id
            engines.append(data)
        return {"engines": engines, "default_engine": default_id}

    # ---- lifecycle ----------------------------------------------------------

    def interrupt(self, engine_id: str) -> None:
        engine = self._engines.get(engine_id)
        if engine is not None:
            engine.interrupt()

    def close(self) -> None:
        for engine in self._engines.values():
            try:
                engine.close()
            except Exception:  # pragma: no cover - best effort
                log.exception("Error cerrando el motor %s", engine.id)
