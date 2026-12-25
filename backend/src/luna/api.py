"""HTTP API (all routes under ``/api``)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import __version__
from .audio import InvalidAudioError, probe_audio
from .config import ALLOWED_EXTENSIONS, MODELS, SUPPORTED_MODELS, Settings
from .db import Database
from .exporters import to_bilingual_txt, to_srt, to_txt, to_vtt
from .jobs import TERMINAL, EventBus, JobManager
from .languages import is_valid_language, language_list
from .schemas import job_detail, job_summary

router = APIRouter(prefix="/api")

_STATUSES = {"queued", "processing", "done", "error", "cancelled"}
_MIME_BY_EXT = {
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "wav": "audio/wav",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "webm": "audio/webm",
    "aac": "audio/aac",
}
_SAFE_STEM_RE = re.compile(r"[^\w\-. ()áéíóúüñÁÉÍÓÚÜÑ]+", re.UNICODE)


class RetryRequest(BaseModel):
    engine: str | None = None


# ---- helpers ----------------------------------------------------------------


def _state(request: Request) -> Any:
    return request.app.state


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _db(request: Request) -> Database:
    return request.app.state.db


def _manager(request: Request) -> JobManager:
    return request.app.state.manager


def sanitize_display_filename(raw: str) -> str:
    """Keep a readable original filename for display/exports; never used on disk."""
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '\r\n\t"<>|?*:')
    name = name.strip().strip(".").strip()
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 170 - len(ext)] + dot + ext) if dot else name[:180]
    return name or "audio"


def _human_duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {secs} s"
    return f"{secs} s"


def _content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii") or "transcript"
    ascii_name = re.sub(r'["\\;\r\n]', "_", ascii_name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def _detail_for(db: Database, manager: JobManager, settings: Settings, job_id: str) -> dict[str, Any]:
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    detail = manager.detail(job_id)
    assert detail is not None
    return detail


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# ---- system -----------------------------------------------------------------


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system_info(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    info = await asyncio.to_thread(request.app.state.engines.system_info)
    return {
        "name": settings.app_name,
        "version": __version__,
        "engines": info["engines"],
        "default_engine": info["default_engine"],
        "default_model": settings.default_model,
        "models": MODELS,
        "languages": language_list(),
        "limits": {
            "max_upload_mb": settings.max_upload_mb,
            "max_duration_minutes": settings.max_duration_minutes,
            "allowed_extensions": list(ALLOWED_EXTENSIONS),
            "max_queue": settings.max_queue,
        },
        "keep_audio": settings.keep_audio,
    }


# ---- jobs -------------------------------------------------------------------


@router.post("/jobs", status_code=202)
async def create_job(
    request: Request,
    file: Annotated[UploadFile, File()],
    language: Annotated[str, Form()] = "auto",
    translate: Annotated[bool, Form()] = True,
    engine: Annotated[str, Form()] = "auto",
    model: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    state = _state(request)
    settings: Settings = state.settings
    db: Database = state.db

    language = (language or "auto").strip().lower() or "auto"
    if not is_valid_language(language):
        raise HTTPException(status_code=422, detail="Idioma no admitido.")
    model = (model or settings.default_model).strip().lower()
    if model not in SUPPORTED_MODELS:
        raise HTTPException(status_code=422, detail=f"Modelo no admitido: {model}")
    engine = (engine or "auto").strip().lower()
    if engine != "auto":
        if engine not in state.engines.engine_ids():
            raise HTTPException(status_code=422, detail=f"Motor no admitido: {engine}")
        status = state.engines.probe_all().get(engine)
        if status is None or not status.available:
            detail = (
                status.error
                if status is not None and status.error
                else "El motor seleccionado no está disponible."
            )
            raise HTTPException(status_code=409, detail=detail)
    if db.active_count() >= settings.max_queue:
        raise HTTPException(
            status_code=429,
            detail="Hay demasiados trabajos en cola. Espera a que terminen algunos antes de subir otro audio.",
        )

    display_name = sanitize_display_filename(file.filename or "")
    ext = display_name.rsplit(".", 1)[-1].lower() if "." in display_name else ""
    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(e.upper() for e in ALLOWED_EXTENSIONS)
        raise HTTPException(status_code=415, detail=f"Formato no admitido. Formatos válidos: {allowed}.")

    job_id = uuid4().hex
    audio_file = f"{job_id}.{ext}"
    audio_path = settings.audio_dir / audio_file
    size = 0
    try:
        with audio_path.open("wb") as handle:
            while True:
                block = await file.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                if size > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"El archivo supera el límite de {settings.max_upload_mb} MB.",
                    )
                handle.write(block)
    except HTTPException:
        audio_path.unlink(missing_ok=True)
        raise
    except OSError as exc:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"No se pudo guardar el archivo: {exc}") from exc
    finally:
        await file.close()

    if size == 0:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="El archivo está vacío.")

    try:
        info = await asyncio.to_thread(probe_audio, audio_path)
    except InvalidAudioError as exc:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    max_seconds = settings.max_duration_minutes * 60
    if info.duration and max_seconds and info.duration > max_seconds:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=413,
            detail=(
                f"El audio dura {_human_duration(info.duration)} y el límite es "
                f"{settings.max_duration_minutes} minutos."
            ),
        )

    db.create_job(
        {
            "id": job_id,
            "filename": display_name,
            "audio_file": audio_file,
            "size_bytes": size,
            "duration": info.duration or None,
            "requested_language": language,
            "translate": translate,
            "translation_state": "pending" if translate else "off",
            "engine_preference": engine,
            "model": model,
        }
    )
    state.manager.submit(job_id)
    return _detail_for(db, state.manager, settings, job_id)


@router.get("/jobs")
async def list_jobs(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status: str | None = Query(None),
) -> dict[str, Any]:
    settings = _settings(request)
    db = _db(request)
    if status is not None and status not in _STATUSES:
        raise HTTPException(status_code=422, detail="Estado no válido.")
    rows = db.list_jobs(limit=limit, offset=offset, status=status)
    return {
        "items": [job_summary(row, settings.audio_dir) for row in rows],
        "total": db.count_jobs(status),
        "limit": limit,
        "offset": offset,
    }


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> dict[str, Any]:
    return _detail_for(_db(request), _manager(request), _settings(request), job_id)


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    state = _state(request)
    db: Database = state.db
    bus: EventBus = state.bus
    manager: JobManager = state.manager
    if db.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")

    async def stream():
        channel = bus.subscribe(job_id)
        try:
            snapshot = manager.detail(job_id)
            yield _sse("snapshot", snapshot)
            if snapshot is None or snapshot["status"] in TERMINAL:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(channel.get(), timeout=15.0)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield _sse(event.type, event.data)
                if event.type == "done":
                    break
                if event.type == "job" and event.data.get("status") in TERMINAL:
                    break
        finally:
            bus.unsubscribe(job_id, channel)

    headers = {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request) -> dict[str, Any]:
    db = _db(request)
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    if row["status"] in TERMINAL:
        raise HTTPException(status_code=409, detail="El trabajo ya ha terminado.")
    _manager(request).cancel(job_id)
    return _detail_for(db, _manager(request), _settings(request), job_id)


@router.post("/jobs/{job_id}/retry")
async def retry_job(
    job_id: str,
    request: Request,
    payload: Annotated[RetryRequest | None, Body()] = None,
) -> dict[str, Any]:
    db = _db(request)
    if db.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    engine = payload.engine if payload is not None else None
    try:
        return _manager(request).retry(job_id, engine_preference=engine)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(job_id: str, request: Request) -> Response:
    db = _db(request)
    settings = _settings(request)
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    if row["status"] in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="Cancela el trabajo antes de eliminarlo.")
    audio_path = settings.audio_dir / row["audio_file"]
    audio_path.unlink(missing_ok=True)
    db.delete_job(job_id)
    return Response(status_code=204)


@router.get("/jobs/{job_id}/audio")
async def job_audio(job_id: str, request: Request) -> FileResponse:
    db = _db(request)
    settings = _settings(request)
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    path: Path = settings.audio_dir / row["audio_file"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="El audio de este trabajo ya no está disponible.")
    ext = row["audio_file"].rsplit(".", 1)[-1].lower()
    return FileResponse(
        path,
        media_type=_MIME_BY_EXT.get(ext, "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/jobs/{job_id}/export")
async def export_job(
    job_id: str,
    request: Request,
    format: str = Query("txt"),
    variant: str = Query("original"),
) -> Response:
    db = _db(request)
    settings = _settings(request)
    fmt = format.lower().strip()
    variant = variant.lower().strip()
    if fmt not in ("txt", "srt", "vtt", "json"):
        raise HTTPException(status_code=422, detail="Formato de exportación no admitido.")
    if variant not in ("original", "translation", "both"):
        raise HTTPException(status_code=422, detail="Variante de exportación no admitida.")
    row = db.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    if row["status"] != "done":
        raise HTTPException(status_code=409, detail="El trabajo aún no ha terminado.")

    original = db.get_segments(job_id, "original")
    translation = db.get_segments(job_id, "translation")
    detail = job_detail(row, original, translation, settings.audio_dir)
    raw_stem = Path(row["filename"]).stem or "transcripcion"
    stem = _SAFE_STEM_RE.sub("_", raw_stem).strip(" ._") or "transcripcion"
    if len(stem) > 80:
        stem = stem[:80]

    if fmt == "json":
        payload = json.dumps(detail, ensure_ascii=False, indent=2)
        filename = f"{stem}.json"
        return Response(
            content=payload.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": _content_disposition(filename), "Cache-Control": "no-store"},
        )

    if variant == "both":
        if fmt != "txt":
            raise HTTPException(
                status_code=422, detail="La variante bilingüe solo está disponible en TXT o JSON."
            )
        if not translation:
            raise HTTPException(status_code=409, detail="Este trabajo no tiene traducción al inglés.")
        body = to_bilingual_txt(original, translation)
        filename = f"{stem}.bilingue.{fmt}"
        media_type = "text/plain; charset=utf-8"
    elif variant == "translation":
        if not translation:
            raise HTTPException(status_code=409, detail="Este trabajo no tiene traducción al inglés.")
        if fmt == "txt":
            body = to_txt(translation)
        elif fmt == "srt":
            body = to_srt(translation)
        else:
            body = to_vtt(translation)
        filename = f"{stem}.en.{fmt}"
        media_type = {
            "txt": "text/plain; charset=utf-8",
            "srt": "application/x-subrip; charset=utf-8",
            "vtt": "text/vtt; charset=utf-8",
        }[fmt]
    else:
        if fmt == "txt":
            body = to_txt(original)
        elif fmt == "srt":
            body = to_srt(original)
        else:
            body = to_vtt(original)
        filename = f"{stem}.{fmt}"
        media_type = {
            "txt": "text/plain; charset=utf-8",
            "srt": "application/x-subrip; charset=utf-8",
            "vtt": "text/vtt; charset=utf-8",
        }[fmt]

    return Response(
        content=body.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": _content_disposition(filename), "Cache-Control": "no-store"},
    )


@router.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def api_not_found(path: str) -> JSONResponse:
    return JSONResponse({"detail": "Ruta no encontrada."}, status_code=404)
