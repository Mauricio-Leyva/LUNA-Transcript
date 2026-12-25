"""FastAPI application factory: API + built frontend + security headers."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .api import router
from .config import Settings, get_settings
from .db import Database
from .engines.manager import EngineManager
from .jobs import EventBus, JobManager

log = logging.getLogger(__name__)

# Applied to HTML served by this app (the built Astro frontend). The dev server
# of Astro is not affected by these headers.
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class SecurityHeadersMiddleware:
    """Adds conservative security headers and asset cache policies."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                content_type = headers.get("content-type", "")
                if content_type.startswith("text/html"):
                    headers.setdefault("Content-Security-Policy", CSP)
                    headers.setdefault("Cache-Control", "no-cache")
                if path.startswith("/_astro/"):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _cleanup_orphan_audio(settings: Settings, db: Database) -> None:
    """Delete audio files whose job no longer exists (e.g. crash during delete)."""
    try:
        known = {row["audio_file"] for row in db.list_jobs(limit=100_000)}
        for path in settings.audio_dir.iterdir():
            if path.is_file() and path.name not in known:
                path.unlink(missing_ok=True)
    except Exception:  # pragma: no cover - best effort housekeeping
        log.exception("No se pudo limpiar el directorio de audio")


def _register_frontend(app: FastAPI, settings: Settings) -> None:
    dist = settings.frontend_dir
    if not (dist / "index.html").is_file():

        @app.get("/", include_in_schema=False)
        async def frontend_missing() -> JSONResponse:
            return JSONResponse(
                {
                    "name": settings.app_name,
                    "version": __version__,
                    "message": (
                        "El frontend aún no está compilado. Ejecuta `npm run build` dentro de frontend/ "
                        "o usa el servidor de desarrollo de Astro (`npm run dev`). La API está en /api/docs."
                    ),
                }
            )

        return

    @app.get("/t", include_in_schema=False)
    async def transcript_redirect(request: Request) -> RedirectResponse:
        query = request.url.query
        return RedirectResponse(url="/t/" + (f"?{query}" if query else ""), status_code=307)

    @app.get("/history", include_in_schema=False)
    async def history_redirect(request: Request) -> RedirectResponse:
        query = request.url.query
        return RedirectResponse(url="/history/" + (f"?{query}" if query else ""), status_code=307)

    app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    engines = EngineManager(settings)
    bus = EventBus()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        bus.bind_loop(asyncio.get_running_loop())
        active_engines = app.state.engines
        manager = JobManager(settings, db, active_engines, bus)
        app.state.manager = manager
        _cleanup_orphan_audio(settings, db)
        threading.Thread(target=active_engines.probe_all, name="luna-engine-probe", daemon=True).start()
        manager.start()
        try:
            yield
        finally:
            manager.stop()
            db.close()

    app = FastAPI(
        title="LUNA Transcript API",
        description="Transcribe audio with Whisper (GPU + CPU), translate to English and export the result.",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.engines = engines
    app.state.bus = bus
    app.state.manager = None
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(router)

    @app.get("/health", include_in_schema=False)
    async def health_alias() -> dict[str, str]:
        # Some proxies/monitors probe /health instead of /api/health.
        return {"status": "ok", "version": __version__}

    _register_frontend(app, settings)
    return app
