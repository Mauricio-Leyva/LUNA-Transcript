# syntax=docker/dockerfile:1.7
# LUNA Transcript — single-container image: FastAPI API + built Astro frontend.
# CPU transcription works out of the box (faster-whisper, int8). For NVIDIA GPUs
# on Linux see the README ("GPU acceleration").

# ---------- 1. frontend (Astro + Vue islands + Tailwind) ----------------------
FROM node:24-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 2. runtime --------------------------------------------------------
FROM python:3.13-slim AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    LUNA_DATA_DIR=/data \
    LUNA_FRONTEND_DIR=/app/frontend/dist \
    LUNA_HOST=0.0.0.0 \
    LUNA_PORT=8000 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies + project first (this layer is cached unless the lockfile changes).
COPY pyproject.toml uv.lock README.md ./
COPY backend ./backend
RUN uv sync --frozen --no-dev

# Built frontend from stage 1.
COPY --from=frontend /app/frontend/dist ./frontend/dist

# Run as an unprivileged user with a writable data directory (SQLite + audio + models).
RUN groupadd --system luna \
    && useradd --system --gid luna --uid 10001 --home-dir /app luna \
    && mkdir -p /data \
    && chown -R luna:luna /data /app
USER luna

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["luna", "serve", "--host", "0.0.0.0", "--port", "8000"]
