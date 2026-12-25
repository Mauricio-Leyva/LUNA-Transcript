"""Background job queue, worker and live event bus.

One worker thread processes jobs sequentially: Whisper models are not meant to
run concurrently inside the same process/GPU, and a queue keeps memory usage
predictable. Progress and partial segments are pushed to API subscribers over
server-sent events.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import shutil
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .db import Database, utc_now
from .engines.base import BaseEngine, Callbacks, EngineError, JobCancelled, SegmentData
from .engines.manager import EngineManager
from .schemas import job_detail, job_summary

log = logging.getLogger(__name__)
TERMINAL = {"done", "error", "cancelled"}


@dataclass
class Event:
    type: str
    data: dict[str, Any]


class EventBus:
    """Fan-out of job events to SSE subscribers (thread-safe publish)."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: dict[str, set[asyncio.Queue[Event]]] = defaultdict(set)
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, job_id: str) -> asyncio.Queue[Event]:
        channel: asyncio.Queue[Event] = asyncio.Queue(maxsize=1024)
        with self._lock:
            self._subs[job_id].add(channel)
        return channel

    def unsubscribe(self, job_id: str, channel: asyncio.Queue[Event]) -> None:
        with self._lock:
            channels = self._subs.get(job_id)
            if channels is not None:
                channels.discard(channel)
                if not channels:
                    self._subs.pop(job_id, None)

    def publish(self, job_id: str, event_type: str, data: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with self._lock:
            channels = list(self._subs.get(job_id, ()))
        if not channels:
            return
        for channel in channels:
            try:
                loop.call_soon_threadsafe(self._deliver, channel, Event(event_type, data))
            except RuntimeError:  # loop closed while shutting down
                return

    @staticmethod
    def _deliver(channel: asyncio.Queue[Event], event: Event) -> None:
        try:
            channel.put_nowait(event)
        except asyncio.QueueFull:  # slow consumer: drop the oldest event
            try:
                channel.get_nowait()
                channel.put_nowait(event)
            except Exception:
                pass

    def subscriber_count(self, job_id: str) -> int:
        with self._lock:
            return len(self._subs.get(job_id, ()))


class JobManager:
    def __init__(self, settings: Settings, db: Database, engines: EngineManager, bus: EventBus) -> None:
        self.settings = settings
        self.db = db
        self.engines = engines
        self.bus = bus
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._cancel_flags: dict[str, threading.Event] = {}
        self._flags_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._current: str | None = None
        self._current_engine: BaseEngine | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        queued = self.db.recover_after_restart()
        shutil.rmtree(self.settings.tmp_dir, ignore_errors=True)
        self.settings.tmp_dir.mkdir(parents=True, exist_ok=True)
        for job_id in queued:
            self._queue.put(job_id)
        self._thread = threading.Thread(target=self._run, name="luna-worker", daemon=True)
        self._thread.start()
        log.info("Worker iniciado (%d trabajo(s) en cola)", len(queued))

    def stop(self) -> None:
        self._stop.set()
        with self._state_lock:
            current = self._current
        if current:
            self._signal_cancel(current)
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=15)
        self.engines.close()

    def submit(self, job_id: str) -> None:
        with self._flags_lock:
            self._cancel_flags.pop(job_id, None)
        self._queue.put(job_id)

    # ---- public operations --------------------------------------------------

    def detail(self, job_id: str) -> dict[str, Any] | None:
        row = self.db.get_job(job_id)
        if row is None:
            return None
        return job_detail(
            row,
            self.db.get_segments(job_id, "original"),
            self.db.get_segments(job_id, "translation"),
            self.settings.audio_dir,
        )

    def cancel(self, job_id: str) -> bool:
        row = self.db.get_job(job_id)
        if row is None or row["status"] in TERMINAL:
            return False
        self._signal_cancel(job_id)
        if row["status"] == "queued":
            self.db.update_job(job_id, status="cancelled", phase="cancelled", finished_at=utc_now())
            self._publish_job(job_id)
        return True

    def retry(self, job_id: str, engine_preference: str | None = None) -> dict[str, Any]:
        row = self.db.get_job(job_id)
        if row is None:
            raise KeyError(job_id)
        if row["status"] not in ("error", "cancelled"):
            raise ValueError("Solo se pueden reintentar trabajos fallidos o cancelados.")
        audio_path = self.settings.audio_dir / row["audio_file"]
        if not audio_path.is_file():
            raise ValueError("El audio de este trabajo ya no está disponible. Vuelve a subirlo.")
        preference = engine_preference or row["engine_preference"]
        if preference != "auto":
            if preference not in self.engines.engine_ids():
                raise ValueError(f"Motor desconocido: {preference}")
            status = self.engines.probe_all().get(preference)
            if status is None or not status.available:
                detail = f" {status.error}" if status is not None and status.error else ""
                raise ValueError(f"El motor «{preference}» no está disponible.{detail}")
        self.db.clear_segments(job_id)
        self.db.update_job(
            job_id,
            status="queued",
            phase="queued",
            progress=0.0,
            error=None,
            started_at=None,
            finished_at=None,
            processing_seconds=None,
            language=None,
            language_probability=None,
            translation_state="pending" if row["translate"] else "off",
            engine=None,
            device=None,
            engine_preference=preference,
        )
        self.submit(job_id)
        self._publish_job(job_id)
        return self.detail(job_id)  # type: ignore[return-value]

    # ---- internals ----------------------------------------------------------

    def _signal_cancel(self, job_id: str) -> None:
        with self._flags_lock:
            flag = self._cancel_flags.setdefault(job_id, threading.Event())
            flag.set()
        with self._state_lock:
            engine = self._current_engine if self._current == job_id else None
        if engine is not None:
            try:
                engine.interrupt()
            except Exception:  # pragma: no cover - best effort
                log.exception("Error interrumpiendo el motor %s", engine.id)

    def _publish_job(self, job_id: str, event_type: str = "job") -> None:
        row = self.db.get_job(job_id)
        if row is not None:
            self.bus.publish(job_id, event_type, job_summary(row, self.settings.audio_dir))

    def _fail(self, job_id: str, message: str, started: float | None = None) -> None:
        row = self.db.get_job(job_id)
        if row is None or row["status"] in TERMINAL:
            return
        elapsed = (
            round(time.monotonic() - started, 2) if started is not None else row.get("processing_seconds")
        )
        self.db.clear_segments(job_id)
        self.db.update_job(
            job_id,
            status="error",
            phase="error",
            error=message[:1200],
            finished_at=utc_now(),
            processing_seconds=elapsed,
        )
        self._publish_job(job_id)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if job_id is None:
                break
            try:
                self._process(job_id)
            except Exception as exc:  # pragma: no cover - last-resort safety net
                log.exception("Error inesperado procesando %s", job_id)
                try:
                    self._fail(job_id, f"Error inesperado: {exc}")
                except Exception:
                    log.exception("No se pudo marcar %s como fallido", job_id)

    def _process(self, job_id: str) -> None:
        row = self.db.get_job(job_id)
        if row is None or row["status"] != "queued":
            return
        with self._flags_lock:
            flag = self._cancel_flags.setdefault(job_id, threading.Event())
        if flag.is_set():
            self.db.update_job(job_id, status="cancelled", phase="cancelled", finished_at=utc_now())
            self._publish_job(job_id)
            return

        audio_path = self.settings.audio_dir / row["audio_file"]
        if not audio_path.is_file():
            self._fail(job_id, "No se encontró el archivo de audio del trabajo. Vuelve a subirlo.")
            return
        try:
            engine = self.engines.resolve(row["engine_preference"])
        except EngineError as exc:
            self._fail(job_id, str(exc))
            return

        work_dir = self.settings.tmp_dir / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        status = self.engines.probe_all().get(engine.id)
        device_label = status.device_label if status is not None else engine.device_label
        want_translate = bool(row["translate"])
        language = None if row["requested_language"] in (None, "", "auto") else row["requested_language"]
        model = row["model"]

        with self._state_lock:
            self._current = job_id
            self._current_engine = engine

        try:
            self.db.update_job(
                job_id,
                status="processing",
                phase="loading",
                progress=0.02,
                engine=engine.id,
                device=device_label,
                started_at=utc_now(),
                error=None,
                translation_state="pending" if want_translate else "off",
            )
            self._publish_job(job_id)

            def on_status(message: str) -> None:
                log.info("[%s] %s", job_id[:8], message)

            engine.prepare(model, on_status=on_status)
            if flag.is_set():
                raise JobCancelled()

            def make_callbacks(phase: str, start_ratio: float, end_ratio: float) -> Callbacks:
                state = {"last": -1.0, "index": 0}

                def on_segment(seg: SegmentData) -> None:
                    if flag.is_set():
                        return
                    index = state["index"]
                    state["index"] = index + 1
                    self.db.add_segment(job_id, phase, index, seg.start, seg.end, seg.text)
                    self.bus.publish(
                        job_id,
                        "segment",
                        {
                            "job_id": job_id,
                            "phase": phase,
                            "segment": {
                                "index": index,
                                "start": round(seg.start, 3),
                                "end": round(seg.end, 3),
                                "text": seg.text,
                            },
                        },
                    )

                def on_progress(ratio: float | None) -> None:
                    if ratio is None or flag.is_set():
                        return
                    ratio = min(1.0, max(0.0, ratio))
                    overall = start_ratio + (end_ratio - start_ratio) * ratio
                    if overall < state["last"] + 0.004 and overall < 0.999:
                        return
                    state["last"] = overall
                    self.db.update_job(job_id, progress=round(overall, 4))
                    self.bus.publish(
                        job_id,
                        "progress",
                        {"job_id": job_id, "progress": round(overall, 4), "phase": phase},
                    )

                return Callbacks(on_segment=on_segment, on_progress=on_progress, is_cancelled=flag.is_set)

            prepared = engine.prepare_audio(audio_path, work_dir)
            if flag.is_set():
                raise JobCancelled()

            transcribe_end = 0.55 if want_translate else 0.97
            self.db.update_job(job_id, phase="transcribing", progress=0.05)
            self._publish_job(job_id)
            result = engine.transcribe(
                prepared,
                task="transcribe",
                language=language,
                model=model,
                cb=make_callbacks("original", 0.05, transcribe_end),
            )
            detected = result.language or language or "en"
            duration = result.duration or row.get("duration")
            self.db.update_job(
                job_id,
                language=detected,
                language_probability=result.language_probability,
                duration=duration,
            )

            translation_state = "off"
            if want_translate:
                if detected == "en":
                    translation_state = "skipped"
                    self.db.update_job(
                        job_id,
                        translation_state="skipped",
                        progress=max(0.97, transcribe_end),
                        phase="transcribing",
                    )
                    self._publish_job(job_id)
                else:
                    self.db.update_job(
                        job_id, translation_state="running", phase="translating", progress=0.55
                    )
                    self._publish_job(job_id)
                    engine.transcribe(
                        prepared,
                        task="translate",
                        language=detected,
                        model=model,
                        cb=make_callbacks("translation", 0.55, 0.97),
                    )
                    translation_state = "done"
                    self.db.update_job(job_id, translation_state="done")

            elapsed = round(time.monotonic() - started, 2)
            self.db.update_job(
                job_id,
                status="done",
                phase="done",
                progress=1.0,
                finished_at=utc_now(),
                processing_seconds=elapsed,
                error=None,
                translation_state=translation_state,
            )
            detail = self.detail(job_id)
            self.bus.publish(job_id, "done", detail or {})
            if not self.settings.keep_audio:
                try:
                    audio_path.unlink(missing_ok=True)
                except OSError:
                    log.warning("[%s] No se pudo borrar el audio %s", job_id[:8], audio_path)
            log.info(
                "[%s] Terminado en %.1fs · motor=%s · modelo=%s · idioma=%s",
                job_id[:8],
                elapsed,
                engine.id,
                model,
                detected,
            )
        except JobCancelled:
            log.info("[%s] Cancelado", job_id[:8])
            self.db.clear_segments(job_id)
            self.db.update_job(
                job_id,
                status="cancelled",
                phase="cancelled",
                finished_at=utc_now(),
                processing_seconds=round(time.monotonic() - started, 2),
                translation_state="pending" if want_translate else "off",
            )
            self._publish_job(job_id)
        except EngineError as exc:
            log.error("[%s] %s", job_id[:8], exc)
            self._fail(job_id, str(exc), started=started)
        except Exception as exc:
            log.exception("[%s] Error inesperado", job_id[:8])
            self._fail(job_id, f"Error inesperado durante la transcripción: {exc}", started=started)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            with self._state_lock:
                self._current = None
                self._current_engine = None
            with self._flags_lock:
                self._cancel_flags.pop(job_id, None)
