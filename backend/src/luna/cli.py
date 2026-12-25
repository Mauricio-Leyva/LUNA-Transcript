"""``luna`` command line: serve the app or inspect the engine setup."""

from __future__ import annotations

import argparse
import contextlib
import sys
from pathlib import Path

from . import __version__
from .config import MODELS, Settings, get_settings


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    host = args.host or settings.host
    port = args.port or settings.port
    if not (settings.frontend_dir / "index.html").is_file():
        print(
            "[luna] Aviso: frontend sin compilar en "
            f"{settings.frontend_dir}. La API funcionará, pero / mostrará un aviso.\n"
            "[luna] Compílalo con:  cd frontend && npm install && npm run build",
            file=sys.stderr,
        )
    reload_dirs = None
    if args.reload:
        source_dir = Path(__file__).resolve().parents[1]
        reload_dirs = [str(source_dir)]
    uvicorn.run(
        "luna.asgi:app",
        host=host,
        port=port,
        reload=args.reload,
        reload_dirs=reload_dirs,
        log_level=settings.log_level.lower(),
    )
    return 0


def _cmd_doctor(_: argparse.Namespace) -> int:
    import logging

    logging.disable(logging.CRITICAL)
    from .engines.manager import EngineManager
    from .engines.whisper_cpp import find_whisper_server

    settings: Settings = get_settings()
    print(f"LUNA Transcript {__version__}")
    print(f"  Directorio de datos : {settings.data_dir}")
    frontend = settings.frontend_dir
    print(
        f"  Frontend            : {frontend} ({'compilado' if (frontend / 'index.html').is_file() else 'sin compilar'})"
    )
    print(f"  Modelo por defecto  : {settings.default_model}")
    print("  Motores:")
    manager = EngineManager(settings)
    statuses = manager.probe_all()
    default = manager.default_engine_id
    for engine_id, status in statuses.items():
        mark = "*" if engine_id == default else " "
        state = "disponible" if status.available else "no disponible"
        print(f"    [{mark}] {engine_id:<15} {status.device_label}  ({state})")
        if status.error:
            print(f"        → {status.error}")
    binary = find_whisper_server(settings)
    if binary:
        print(f"  whisper-server      : {binary}")
    print("  Modelos disponibles : " + ", ".join(m["id"] for m in MODELS))
    manager.close()
    return 0 if default else 1


def _cmd_version(_: argparse.Namespace) -> int:
    print(__version__)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="luna", description="LUNA Transcript — local speech-to-text with Whisper."
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="Arranca la API y el frontend compilado")
    serve.add_argument("--host", help="Interfaz de escucha (por defecto LUNA_HOST o 127.0.0.1)")
    serve.add_argument("--port", type=int, help="Puerto (por defecto LUNA_PORT o 8000)")
    serve.add_argument("--reload", action="store_true", help="Recarga automática en desarrollo")
    serve.set_defaults(func=_cmd_serve)
    doctor = sub.add_parser("doctor", help="Muestra el estado de motores, modelos y rutas")
    doctor.set_defaults(func=_cmd_doctor)
    version = sub.add_parser("version", help="Muestra la versión")
    version.set_defaults(func=_cmd_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["serve", *(argv or [])])
    try:
        return int(args.func(args))
    except KeyboardInterrupt:  # pragma: no cover
        return 130
