# LUNA Transcript

**Local speech-to-text with Whisper — live progress, timestamps, English translation and exports. GPU or CPU, no cloud.**

[![CI](https://github.com/Mauricio-Leyva/LUNA-Transcript/actions/workflows/ci.yml/badge.svg)](https://github.com/Mauricio-Leyva/LUNA-Transcript/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-8b5cf6.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)](pyproject.toml)
[![Astro + Vue](https://img.shields.io/badge/frontend-Astro%20%2B%20Vue%20%2B%20Tailwind-ff5d01.svg)](frontend/package.json)

LUNA Transcript is the 2.0 rewrite of a small Flask demo from 2023. Upload an audio file, watch it being
transcribed live, replay it with clickable time-synced paragraphs, read the original next to its English
translation, search across it, and export it as TXT, SRT, WebVTT or JSON. Everything runs on your machine
and the audio never leaves it.

![LUNA Transcript home](docs/screenshots/home.png)

## Highlights

- **Live transcription** — server-sent events stream real progress and segments as Whisper produces them.
- **GPU *and* CPU** — two engines behind one interface:
  - `whisper.cpp` (`whisper-server`): AMD GPUs via ROCm/HIP on Windows and Linux, Vulkan, CUDA, Metal, or plain CPU.
  - `faster-whisper` (CTranslate2): fast CPU inference with `int8`, and NVIDIA CUDA when available.
  - Automatic selection (GPU first), a per-upload engine picker, and one-click **retry on the other engine** if something fails.
- **One pass per task, zero wasted work** — the audio is decoded once; the English translation pass only runs when you ask for it *and* the audio is not already in English. Model is loaded once and kept warm.
- **Long audio handled properly** — files are queued, processed by a single worker (no GPU/RAM fights), chunked at silences for `whisper.cpp` progress reporting, and can be cancelled mid-flight.
- **Result viewer** — sticky audio player (speed control, ±5 s, keyboard shortcuts), bilingual side-by-side view aligned by time, accent-insensitive search with highlights, auto-follow playback, click any paragraph or time chip to jump.
- **Exports** — TXT, SRT, WebVTT and JSON, per language or bilingual (original + English).
- **History** — SQLite-backed, with filters, search, live polling of running jobs, two-step delete confirmation and orphan cleanup.
- **Model picker** — `tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `large-v3`; downloaded on first use and cached under `data/models`.
- **Privacy by default** — binds to `127.0.0.1`, no telemetry, no external CDNs, self-hosted fonts; uploaded files are stored under a random UUID and validated by decoding them (not by extension).
- **Modern stack** — FastAPI + SQLite backend; Astro 7 + Vue 3 islands + TypeScript + Tailwind CSS 4 frontend, served by the same process. Dark ("ink room") and light ("paper") themes, Instrument Sans + Newsreader type, one warm lamplight accent, no gradients or glow: responsive and keyboard-friendly.
- **Ships with batteries** — `uv` + lockfile, Ruff, 70 pytest tests, Astro/TS type-check, GitHub Actions CI, multi-stage Dockerfile + Compose, Windows GPU installer script.

| Processing, live | Transcript, bilingual + synced player |
| --- | --- |
| ![Processing](docs/screenshots/processing.png) | ![Transcript](docs/screenshots/transcript.png) |
| **Search with highlight** | **Export menu** |
| ![Search](docs/screenshots/search.png) | ![Export](docs/screenshots/export.png) |
| **Light theme** | **History** |
| ![Light theme](docs/screenshots/light.png) | ![History](docs/screenshots/history.png) |
| **Actionable errors with engine fallback** | |
| ![Error](docs/screenshots/error.png) | |

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/), Node.js 22+ (24 recommended), and Git. No `ffmpeg` needed:
audio is decoded with PyAV (bundled with `faster-whisper`). Python 3.13 is used by default; `uv` can install it.

```bash
git clone https://github.com/Mauricio-Leyva/LUNA-Transcript.git
cd LUNA-Transcript

# Backend dependencies (also installs the `luna` command in .venv)
uv sync

# Build the frontend once (static files served by FastAPI)
cd frontend && npm install && npm run build && cd ..

# Check engines and paths (optional but useful)
uv run luna doctor

# Start everything on http://127.0.0.1:8000
uv run luna serve
```

On first use the default model (`small`, the same one the original app used) is downloaded from Hugging Face
and cached in `data/models/`. Stop the server with `Ctrl+C`; running jobs are recovered on the next start.

> Windows note: if PowerShell blocks `npm.ps1`, use `npm.cmd` or `cmd /c npm ...`.

## GPU acceleration

| Engine | Best for | GPU backends | CPU |
| --- | --- | --- | --- |
| **whisper.cpp** (`whisper-server`) | AMD GPUs (ROCm/HIP on Windows/Linux), universal Vulkan | ROCm/HIP, Vulkan, CUDA, Metal | Yes |
| **faster-whisper** (CTranslate2) | NVIDIA CUDA, and fast CPU (`int8`) | NVIDIA CUDA | Yes (default) |

`LUNA_ENGINE=auto` picks a GPU engine when one is available and falls back to CPU otherwise. You can also
choose the engine per upload in the UI.

### Windows + AMD (ROCm/HIP) — one command

For Radeon RX 9000 / 7000 / 6000 series, the installer downloads a prebuilt `whisper-server` and its matching
ROCm runtime (published by [Unsloth](https://github.com/unslothai/whisper.cpp)), verifies their SHA-256 checksums
and installs them into `data/bin/whisper-gpu/`, where LUNA discovers them automatically:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_gpu_engine.ps1 -Backend rocm -Gfx gfx120X
uv run luna doctor
# [*] whisper-cpp     GPU · ROCm · AMD Radeon RX 9060 XT  (disponible)
# [ ] faster-whisper  CPU · int8 · 6 hilos                (disponible)
```

Pick the `-Gfx` family that matches your card: `gfx120X` (RX 9060/9070), `gfx110X` (RX 7700/7800/7900),
`gfx103X` (RX 6800/6900), `gfx1150` / `gfx1151` (Strix), `gfx908` / `gfx90a` (Instinct).

- Any other Vulkan-capable GPU: `-Backend vulkan` (small download, works on AMD and Intel).
- No GPU: `-Backend cpu`.
- Add `-Latest` to resolve the newest published release instead of the pinned, tested pair.
- If you use a ROCm build from somewhere else (for example the one Unsloth Studio ships in `~/.unsloth/whisper.cpp`),
  LUNA also auto-discovers it. The engine takes care of pointing rocBLAS/hipBLASLt at their kernel databases
  (`ROCBLAS_TENSILE_LIBPATH`, `HIPBLASLT_TENSILE_LIBPATH`) when they live in a sibling `llama.cpp` build folder;
  override with `LUNA_ROCM_RUNTIME_DIR` or point `LUNA_WHISPER_SERVER` at any `whisper-server` binary you already have.

### NVIDIA CUDA

`faster-whisper` uses CUDA automatically when CTranslate2 can see a device and the CUDA runtime libraries
(cuBLAS, cuDNN 9) are available. Use `LUNA_FASTER_WHISPER_DEVICE=cuda` to force it. For `whisper.cpp` on CUDA,
install a CUDA build of `whisper-server` and set `LUNA_WHISPER_SERVER` to its path.

### Measured on this machine

Windows 11 · Ryzen 5 5500 · 32 GB RAM · AMD Radeon RX 9060 XT 16 GB (ROCm/HIP):

| Clip | Model | Engine | Work | Time |
| --- | --- | --- | --- | --- |
| 29.5 s Spanish speech | `small` | whisper.cpp · GPU ROCm | transcribe + translate | **7 s** (incl. 1.9 s server start) |
| 29.5 s Spanish speech | `small` | faster-whisper · CPU int8 | transcribe + translate | ~12 s (warm model) |
| 3 min 06 s Spanish speech | `small` | whisper.cpp · GPU ROCm | transcribe | **7 s** |

## Configuration

Copy `.env.example` to `.env` and edit what you need. Every setting has a sensible default.

| Variable | Default | Description |
| --- | --- | --- |
| `LUNA_HOST` / `LUNA_PORT` | `127.0.0.1` / `8000` | Where `luna serve` listens. |
| `LUNA_DATA_DIR` | `data` | SQLite DB, audio, downloaded models, scratch space. |
| `LUNA_FRONTEND_DIR` | `frontend/dist` | Built Astro site served by FastAPI. |
| `LUNA_MODEL` | `small` | Default model: `tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `large-v3`. |
| `LUNA_ENGINE` | `auto` | `auto` (GPU first) or force `whisper-cpp` / `faster-whisper`. |
| `LUNA_BEAM_SIZE` | `5` | Decoding beam size (quality). |
| `LUNA_CPU_THREADS` | `0` | Inference threads; `0` = half of the logical cores. |
| `LUNA_VAD` | `true` | Silero VAD for faster-whisper (skips silence, fewer hallucinations). |
| `LUNA_FASTER_WHISPER_DEVICE` | `auto` | `auto`, `cpu` or `cuda`. |
| `LUNA_FASTER_WHISPER_COMPUTE` | `auto` | `int8` on CPU, `float16` on CUDA, or force one. |
| `LUNA_WHISPER_SERVER` | *(auto)* | Path to a `whisper-server` binary. |
| `LUNA_ROCM_RUNTIME_DIR` | *(auto)* | Folder containing `rocblas/library` and `hipblaslt/library` for ROCm builds. |
| `LUNA_WHISPER_CPP_CHUNK_SECONDS` | `180` | Long audio is cut at silences into chunks of roughly this size. |
| `LUNA_WHISPER_CPP_MAX_LEN` | `140` | Max characters per segment returned by whisper.cpp. |
| `LUNA_KEEP_AUDIO` | `true` | Keep audio for playback in history; deleting a transcript deletes its audio. |
| `LUNA_MAX_UPLOAD_MB` | `250` | Upload size limit. |
| `LUNA_MAX_DURATION_MINUTES` | `240` | Audio duration limit. |
| `LUNA_MAX_QUEUE` | `20` | Maximum queued + running jobs. |

## How it works

```mermaid
flowchart LR
    subgraph Browser["Astro + Vue islands"]
        UP[UploadStudio] -->|multipart + progress| API
        TV[TranscriptViewer] -->|EventSource| API
        HL[HistoryList] --> API
    end
    subgraph Server["FastAPI (single process)"]
        API[/api/jobs, /events, /export/] --> DB[(SQLite)]
        API --> Q[[Job queue<br/>1 worker thread]]
        Q --> EM{EngineManager}
        EM --> FW[faster-whisper<br/>CPU int8 / CUDA]
        EM --> WC[whisper-server<br/>ROCm / Vulkan / CUDA / CPU]
        Q --> BUS((EventBus SSE))
        BUS --> API
        API --> DIST[frontend/dist]
    end
```

- **Upload** (`POST /api/jobs`) streams the file to `data/audio/<uuid>.<ext>` while enforcing the size limit,
  validates it by decoding with PyAV (real audio, duration limit), stores a `queued` row in SQLite and enqueues it.
- **Worker** processes one job at a time: `loading → transcribing → translating → done`. Progress and each new
  segment are persisted immediately (so a reconnecting browser gets a full `snapshot`) and published on the event bus.
- **faster-whisper** decodes audio once to a 16 kHz float32 array and streams segments from the model generator.
- **whisper.cpp** runs as a local `whisper-server` child process (random free port). Audio is decoded once,
  long files are cut at detected silences (`engines/chunking.py`, pure NumPy), chunks are posted to
  `/inference` with `verbose_json`, and progress percentages parsed from the server log are combined with
  chunk counts. Cancelling kills the in-flight request immediately; the server restarts for the next job.
- **Translation** uses Whisper's `translate` task (English) in a second pass, skipped when the detected/source
  language is already English or when translation is turned off.
- **Frontend** is static: `index.html` + hashed `_astro/*` assets (immutable cache headers). The API serves a
  strict CSP, `nosniff`, `no-referrer` and frame-deny headers on HTML. In development, Astro proxies `/api` to
  the backend.
- **Crash safety**: on startup, jobs left in `processing` are marked as interrupted (retryable — the audio is
  still there) and `queued` jobs are re-enqueued. Orphaned audio files are removed.

### Project layout

```
backend/src/luna/
  main.py            FastAPI factory, security headers, static frontend, lifespan
  api.py             REST + SSE endpoints
  jobs.py            JobManager (queue/worker), EventBus, retries, cancellation
  engines/
    manager.py       engine probing, GPU-first default, selection
    faster_whisper.py  CTranslate2 engine (CPU int8 / CUDA)
    whisper_cpp.py   whisper-server lifecycle, ROCm/Vulkan/CUDA detection, chunked requests
    chunking.py      silence-aware chunk planner (NumPy)
  audio.py           PyAV probing + decoding to 16 kHz PCM
  db.py              SQLite repository (jobs, segments)
  exporters.py       TXT / SRT / WebVTT formatting
  languages.py       Whisper language table + name/code normalisation
  config.py          pydantic-settings (LUNA_* env vars)
  cli.py             `luna serve`, `luna doctor`, `luna version`
backend/tests/       pytest suite (70 tests)
frontend/src/
  pages/             index.astro, history.astro, t.astro, 404.astro
  components/        UploadStudio.vue, JobProgress.vue, TranscriptViewer.vue,
                     AudioPlayer.vue, HistoryList.vue, Logo.astro
  lib/               API client, SSE client, job stream composable, alignment, search, formatting
  styles/global.css  design tokens + Tailwind 4 layers
scripts/install_gpu_engine.ps1   Windows GPU whisper.cpp installer (ROCm / Vulkan / CPU)
```

## API

Interactive docs: `http://127.0.0.1:8000/api/docs`.

| Method & path | Description |
| --- | --- |
| `GET /api/health` | Liveness probe. |
| `GET /api/system` | Engines + devices + default, models, languages, limits. |
| `POST /api/jobs` | Upload (`file`, `language=auto`, `translate=true`, `engine=auto`, `model=…`). Returns `202` + job. |
| `GET /api/jobs` | History (`limit`, `offset`, `status`). |
| `GET /api/jobs/{id}` | Full job with `segments` (original), `translation`, `text`, `translation_text`. |
| `GET /api/jobs/{id}/events` | SSE stream: `snapshot`, `job`, `progress`, `segment`, `done`. Closes on terminal state. |
| `POST /api/jobs/{id}/cancel` | Cancel a queued or running job. |
| `POST /api/jobs/{id}/retry` | Retry an `error`/`cancelled` job; optional JSON body `{"engine": "faster-whisper"}`. |
| `DELETE /api/jobs/{id}` | Delete a finished job, its segments and its audio. |
| `GET /api/jobs/{id}/audio` | Audio file with HTTP Range support (seeking). |
| `GET /api/jobs/{id}/export?format=txt\|srt\|vtt\|json&variant=original\|translation\|both` | Download an export. `both` is TXT only; JSON always contains everything. |

Errors are JSON (`{"detail": "…"}`) with meaningful status codes: `413` (too large / too long),
`415` (unsupported format), `422` (invalid audio or options), `409` (conflict: active job, missing translation,
engine unavailable), `429` (queue full).

## Using the app

1. **Drop** an audio file (or click, or paste with `Ctrl+V`). MP3, M4A, WAV, FLAC, OGG, OGA, OPUS, WEBM, AAC and MP4
   audio are accepted, up to 250 MB / 4 h by default. Pick language, model, engine and whether to translate to English.
2. **Watch it work**: upload progress, then phase, percentage, ETA estimate, elapsed time, step tracker and live
   segments. You can cancel at any time; closing the tab is safe.
3. **Explore the transcript**:
   - Play/pause with `Space`, seek ±5 s with `←`/`→`, change speed with the rate button.
   - Click any paragraph or time chip to play from that point; active paragraphs highlight and scroll into view.
   - Switch between **Bilingüe**, **Original** and **Traducción**; search is case- and accent-insensitive and
     highlights matches in both languages.
   - Copy the visible text or export TXT, SRT, VTT, JSON (per language, plus a bilingual TXT).
4. **History** lists everything with filters, search, live progress for running jobs and two-step delete.
5. If a job fails, the error is shown as reported by the engine and you can **retry on the other engine**
   (for example GPU → CPU) without uploading the audio again.

Privacy: audio is stored in `data/audio/` so transcripts can be replayed, and it is deleted together with the
transcript. Set `LUNA_KEEP_AUDIO=false` to delete audio as soon as a job succeeds (retries after a failure still
work until you delete the job).

## Docker

```bash
docker compose up --build -d      # http://127.0.0.1:8000
```

- Multi-stage build: Node 24 builds the Astro site, `python:3.13-slim` runs FastAPI as a non-root user.
- Named volume `luna-data` mounted at `/data` (SQLite, audio, models). The CPU engine (`faster-whisper`, `int8`)
  works out of the box; the image was built and tested end-to-end (upload → transcribe → translate → export → delete).
- GPU note: the image is CPU-only. On Linux with an NVIDIA GPU you can install CUDA libraries for CTranslate2 in a
  derived image and pass `--gpus all`; on Windows use the native install above (ROCm via `scripts/install_gpu_engine.ps1`).

## Development

```bash
# Backend with auto-reload on http://127.0.0.1:8000
uv run luna serve --reload

# Frontend dev server with HMR on http://localhost:4321 (proxies /api to :8000)
cd frontend && npm run dev

# Quality gates (same as CI)
uv run ruff check backend && uv run ruff format --check backend
uv run pytest --cov=luna --cov-report=term-missing
cd frontend && npm run check && npm run build
```

Useful commands:

```bash
uv run luna doctor     # engines, devices, paths, default model
uv run luna version
uv run luna serve --host 0.0.0.0 --port 8080
```

## Verified scenarios

Beyond the 70 automated tests, the following flows were exercised by hand on Windows 11 + Ryzen 5 5500 +
RX 9060 XT 16 GB through the real UI, engines and Docker image:

- GPU (whisper.cpp, ROCm) Spanish clip: live progress → Spanish transcript + English translation → viewer in
  bilingual mode → playback with active-row sync and seeking → accent-insensitive search → SRT download → delete.
- CPU (faster-whisper, int8) English clip: English detected, translation skipped with an explanatory notice.
- 3-minute clip: cancelled mid-run from the API, opened the cancelled state in the viewer, retried on the GPU
  engine from the UI (status, progress and live segments updated over SSE) → 35 segments in 7 s.
- Forced engine failure (broken `whisper-server`): error panel shows the engine message; **Reintentar en CPU**
  switches engine without re-uploading and completes.
- History: search, filters, inline delete confirmation; light theme; Docker: build, healthcheck, upload → tiny
  model transcribe + translate → export → delete as non-root user.

## Known limitations & ideas

- One job at a time by design (single worker) — best for a personal/local machine; a multi-worker queue with a
  real broker would be the next step for multi-user servers.
- Speaker diarization (who spoke when), transcript editing and translation to languages other than English are
  not implemented.
- The Docker image does not bundle GPU runtimes.

## Credits

- [OpenAI Whisper](https://github.com/openai/whisper) — the models and the original idea of LUNA Transcript.
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (CTranslate2) and [whisper.cpp](https://github.com/ggml-org/whisper.cpp).
- [Unsloth prebuilt whisper.cpp / llama.cpp](https://github.com/unslothai/whisper.cpp) for the Windows ROCm/Vulkan runtimes.
- [FastAPI](https://fastapi.tiangolo.com/), [Astro](https://astro.build/), [Vue](https://vuejs.org/), [Tailwind CSS](https://tailwindcss.com/),
  [Lucide](https://lucide.dev/), [Fontsource](https://fontsource.org/) (Instrument Sans, Newsreader).
- Interface design pass: [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky ([@heydamir](https://x.com/heydamir)), CC BY 4.0.

## License

[MIT](LICENSE) © 2026 Mauricio Leyva
