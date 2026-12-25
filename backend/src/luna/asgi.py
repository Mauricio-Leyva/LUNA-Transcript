"""ASGI entry point (``uvicorn luna.asgi:app``)."""

from __future__ import annotations

import logging

from .config import get_settings
from .main import create_app

_settings = get_settings()
logging.basicConfig(
    level=getattr(logging, _settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
# Third-party libraries are very chatty about downloads and HTTP requests;
# LUNA logs its own progress in luna.jobs / luna.engines.
for _noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "huggingface_hub", "faster_whisper"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

app = create_app(_settings)
