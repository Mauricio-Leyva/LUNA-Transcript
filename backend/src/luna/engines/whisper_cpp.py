"""whisper.cpp engine: GPU (ROCm/HIP, CUDA, Vulkan, Metal) and CPU.

Talks to ``whisper-server`` (the HTTP server shipped with whisper.cpp) over
localhost. The binary is auto-discovered; when it was built with a GPU backend
it uses the GPU, otherwise it falls back to CPU. Long audio is cut at silences
by :mod:`luna.engines.chunking` so progress can be reported live.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from ..audio import TARGET_SAMPLE_RATE, decode_pcm16k, write_wav
from ..config import Settings
from ._winjob import assign_to_kill_on_close_job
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
from .chunking import plan_chunks

log = logging.getLogger(__name__)

MODEL_FILES: dict[str, str] = {
    "tiny": "ggml-tiny.bin",
    "base": "ggml-base.bin",
    "small": "ggml-small.bin",
    "medium": "ggml-medium.bin",
    "large-v3": "ggml-large-v3.bin",
    "large-v3-turbo": "ggml-large-v3-turbo-q5_0.bin",
}
MODEL_SIZES_MB: dict[str, int] = {
    "ggml-tiny.bin": 75,
    "ggml-base.bin": 142,
    "ggml-small.bin": 466,
    "ggml-medium.bin": 1463,
    "ggml-large-v3.bin": 2953,
    "ggml-large-v3-turbo-q5_0.bin": 548,
}
MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"

_PROGRESS_RE = re.compile(r"progress\s*=\s*(\d+)\s*%")
_GPU_NAME_RE = re.compile(r"Device\s+\d+:\s*([^,\n]+)")
_GFX_RE = re.compile(r"\bgfx[0-9a-fA-F]{3,5}\b")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---- binary discovery -------------------------------------------------------


def candidate_binaries(settings: Settings) -> list[Path]:
    """Places searched for ``whisper-server``, in priority order."""
    names = (
        ("whisper-server.exe", "whisper-server")
        if os.name == "nt"
        else ("whisper-server", "whisper-server.exe")
    )
    candidates: list[Path] = []
    if settings.whisper_server:
        candidates.append(Path(settings.whisper_server).expanduser())
    for sub in ("whisper-gpu", "whisper-cpp", "whisper"):
        for name in names:
            candidates.append(settings.bin_dir / sub / name)
            candidates.append(settings.bin_dir / sub / "build" / "bin" / "Release" / name)
            candidates.append(settings.bin_dir / sub / "build" / "bin" / name)
    which = shutil.which("whisper-server")
    if which:
        candidates.append(Path(which))
    home = Path.home()
    for name in names:
        # Unsloth Studio ships a ROCm/HIP build of whisper.cpp for Windows here.
        candidates.append(home / ".unsloth" / "whisper.cpp" / "build" / "bin" / "Release" / name)
        candidates.append(home / ".unsloth" / "whisper.cpp" / "build" / "bin" / name)
    return candidates


def find_whisper_server(settings: Settings) -> Path | None:
    for candidate in candidate_binaries(settings):
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def parse_backend(output: str) -> tuple[str, str, str]:
    """Classify whisper.cpp ``--help``/log output.

    Returns ``(device_kind, device_label, detail)``.
    """
    low = output.lower()
    gpu_match = _GPU_NAME_RE.search(output)
    gpu_name = gpu_match.group(1).strip() if gpu_match else ""
    backend = ""
    # ROCm builds also print "ggml_cuda_init" and use ggml-cuda-hip filenames,
    # so check ROCm/HIP before CUDA.
    if "rocm" in low or "ggml-hip" in low or "ggml-cuda-hip" in low:
        backend = "ROCm"
    elif "ggml-cuda" in low or "cuda devices" in low or "cublas" in low:
        backend = "CUDA"
    elif "vulkan" in low and ("backend" in low or "devices" in low or "ggml-vulkan" in low):
        backend = "Vulkan"
    elif "metal" in low and ("ggml-metal" in low or "metal backend" in low):
        backend = "Metal"
    if backend:
        label = f"GPU · {backend}" + (f" · {gpu_name}" if gpu_name else "")
        return "GPU", label, gpu_name or backend
    return "CPU", "CPU · whisper.cpp", "whisper.cpp (sin GPU)"


# ---- data containers --------------------------------------------------------


@dataclass
class _Chunk:
    path: Path
    start_s: float
    end_s: float


@dataclass
class _PreparedAudio:
    chunks: list[_Chunk]
    duration: float


def rocm_runtime_env(
    binary: Path, probe_output: str = "", configured_dir: str | None = None
) -> dict[str, str]:
    """Environment needed by ROCm/HIP builds of whisper.cpp on Windows.

    The rocBLAS/hipBLASLt kernel databases are not always next to
    ``whisper-server.exe`` (Unsloth Studio, for example, keeps them in its
    ``llama.cpp`` build folder). rocBLAS and hipBLASLt honour
    ``ROCBLAS_TENSILE_LIBPATH`` / ``HIPBLASLT_TENSILE_LIBPATH``; we point them at
    the right folders when found. Variables already set by the user win.
    """
    env: dict[str, str] = {}
    candidates: list[Path] = []
    if configured_dir:
        candidates.append(Path(configured_dir).expanduser())
    candidates.append(binary.parent)
    parts = list(binary.parent.parts)
    for index, part in enumerate(parts):
        if part.lower() == "whisper.cpp":
            candidates.append(Path(*parts[:index], "llama.cpp", *parts[index + 1 :]))
    candidates.append(Path.home() / ".unsloth" / "llama.cpp" / "build" / "bin" / "Release")

    arch_match = _GFX_RE.search(probe_output or "")
    arch = arch_match.group(0).lower() if arch_match else ""

    for candidate in candidates:
        rocblas = candidate / "rocblas" / "library"
        if not rocblas.is_dir():
            continue
        if "ROCBLAS_TENSILE_LIBPATH" not in os.environ and "ROCBLAS_TENSILE_LIBPATH" not in env:
            env["ROCBLAS_TENSILE_LIBPATH"] = str(rocblas)
        hip = candidate / "hipblaslt" / "library"
        if (
            hip.is_dir()
            and "HIPBLASLT_TENSILE_LIBPATH" not in os.environ
            and "HIPBLASLT_TENSILE_LIBPATH" not in env
        ):
            chosen: Path | None = None
            if arch and (hip / arch).is_dir():
                chosen = hip / arch
            elif any(p.is_file() for p in hip.glob("*.dat*")):
                chosen = hip
            else:
                subdirs = sorted(p for p in hip.iterdir() if p.is_dir())
                if arch:
                    family = arch[:6]
                    same_family = [p for p in subdirs if p.name.lower().startswith(family)]
                    if same_family:
                        chosen = same_family[0]
                elif len(subdirs) == 1:
                    chosen = subdirs[0]
            if chosen is not None:
                env["HIPBLASLT_TENSILE_LIBPATH"] = str(chosen)
        if "ROCBLAS_TENSILE_LIBPATH" in env:
            break
    return env


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_open(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class WhisperCppEngine(BaseEngine):
    id = "whisper-cpp"
    name = "whisper.cpp"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._status: EngineStatus | None = None
        self._binary: Path | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._port: int | None = None
        self._model_loaded: str | None = None
        self._recent: deque[str] = deque(maxlen=80)
        self._progress_cb: Any = None
        self._device_label = "whisper.cpp"
        self._probe_output = ""
        self._lock = threading.RLock()

    # ---- capabilities -------------------------------------------------------

    @property
    def device_label(self) -> str:
        return self._device_label

    def probe(self) -> EngineStatus:
        if self._status is not None:
            return self._status
        configured = self.settings.whisper_server
        binary = find_whisper_server(self.settings)
        if binary is None:
            if configured:
                error = f"No existe el binario configurado en LUNA_WHISPER_SERVER: {configured}"
            else:
                error = (
                    "No se encontró whisper-server (whisper.cpp). Ejecuta scripts/install_gpu_engine.ps1 "
                    "o instala un build de whisper.cpp y define LUNA_WHISPER_SERVER."
                )
            self._status = EngineStatus(
                id=self.id,
                name=self.name,
                available=False,
                device_kind="CPU",
                device_label="whisper.cpp no disponible",
                detail="whisper.cpp",
                error=error,
            )
            return self._status
        try:
            completed = subprocess.run(
                [str(binary), "--help"],
                cwd=str(binary.parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=_NO_WINDOW,
            )
            output = (completed.stdout or "") + "\n" + (completed.stderr or "")
        except Exception as exc:
            self._status = EngineStatus(
                id=self.id,
                name=self.name,
                available=False,
                device_kind="CPU",
                device_label="whisper.cpp no disponible",
                detail="whisper.cpp",
                error=f"No se pudo ejecutar {binary.name}: {exc}",
            )
            return self._status
        kind, label, detail = parse_backend(output)
        self._binary = binary
        self._device_label = label
        self._probe_output = output
        log.info("whisper.cpp encontrado en %s (%s)", binary, label)
        self._status = EngineStatus(
            id=self.id,
            name=self.name,
            available=True,
            device_kind=kind,  # type: ignore[arg-type]
            device_label=label,
            detail=detail,
        )
        return self._status

    def _require_binary(self) -> Path:
        status = self.probe()
        if not status.available or self._binary is None:
            raise EngineError(status.error or "whisper.cpp no está disponible.")
        return self._binary

    # ---- model files --------------------------------------------------------

    def model_path(self, model: str) -> Path:
        if model not in MODEL_FILES:
            raise EngineError(f"Modelo no soportado por whisper.cpp: {model}")
        return self.settings.whisper_cpp_models_dir / MODEL_FILES[model]

    def _ensure_model_file(self, model: str, on_status=None) -> Path:
        dest = self.model_path(model)
        if dest.is_file() and dest.stat().st_size > 1_000_000:
            return dest
        filename = MODEL_FILES[model]
        size = MODEL_SIZES_MB.get(filename)
        if on_status:
            on_status(f"Descargando modelo {filename}" + (f" (~{size} MB)" if size else "") + "…")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        url = f"{MODEL_BASE_URL}/{filename}"
        try:
            timeout = httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=30.0)
            with (
                httpx.Client(follow_redirects=True, timeout=timeout) as client,
                client.stream("GET", url) as response,
                part.open("wb") as handle,
            ):
                response.raise_for_status()
                for block in response.iter_bytes(1024 * 1024):
                    handle.write(block)
            part.replace(dest)
        except Exception as exc:
            part.unlink(missing_ok=True)
            raise EngineError(f"No se pudo descargar el modelo {filename}: {exc}") from exc
        log.info("Modelo whisper.cpp descargado: %s", dest)
        return dest

    # ---- server lifecycle ---------------------------------------------------

    def _read_logs(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stderr
        if stream is None:  # pragma: no cover - defensive
            return
        try:
            for raw in stream:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                self._recent.append(line)
                match = _PROGRESS_RE.search(line)
                if match:
                    cb = self._progress_cb
                    if cb is not None:
                        with contextlib.suppress(Exception):
                            cb(min(100, max(0, int(match.group(1)))))
        except Exception:  # pragma: no cover - stream closed during shutdown
            pass

    def _stop_server(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._port = None
            self._model_loaded = None
            self._progress_cb = None
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                with contextlib.suppress(Exception):
                    proc.kill()
        with contextlib.suppress(Exception):
            if proc.stderr is not None:
                proc.stderr.close()

    def _ensure_server(self, model: str, on_status=None) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._model_loaded == model:
                return
        self._stop_server()
        binary = self._require_binary()
        model_file = self._ensure_model_file(model, on_status)
        port = _find_free_port()
        threads = (
            self.settings.cpu_threads if self.settings.cpu_threads > 0 else max(1, (os.cpu_count() or 4) // 2)
        )
        cmd = [
            str(binary),
            "-m",
            str(model_file),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "-t",
            str(threads),
            "-pp",
        ]
        if on_status:
            on_status(f"Iniciando {binary.name} (modelo {model})…")
        self._recent.clear()
        env = os.environ.copy()
        env.update(rocm_runtime_env(binary, self._probe_output, self.settings.rocm_runtime_dir))
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(binary.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=_NO_WINDOW,
            )
        except Exception as exc:
            raise EngineError(f"No se pudo iniciar {binary.name}: {exc}") from exc
        # Windows: make sure the child dies with us even if LUNA is killed abruptly.
        assign_to_kill_on_close_job(proc)
        with self._lock:
            self._proc = proc
            self._port = port
            self._model_loaded = None
            self._progress_cb = None
        threading.Thread(
            target=self._read_logs, args=(proc,), name="luna-whisper-cpp-log", daemon=True
        ).start()

        deadline = time.monotonic() + 300.0
        ready = False
        while time.monotonic() < deadline:
            if self._proc is not proc:
                # interrupt() was called while the server was starting.
                raise JobCancelled()
            if proc.poll() is not None:
                break
            if _port_open(port):
                ready = True
                break
            time.sleep(0.15)
        if not ready:
            tail = " | ".join(list(self._recent)[-6:])
            reason = "el proceso terminó" if proc.poll() is not None else "tiempo de espera agotado"
            stopped = self._proc is proc
            if stopped:
                self._stop_server()
            if self._proc is not proc and proc.poll() is None:
                raise JobCancelled()
            raise EngineError(f"whisper.cpp no pudo iniciarse ({reason}). {tail}".strip())
        time.sleep(0.25)
        with self._lock:
            if self._proc is not proc:
                raise JobCancelled()
            self._model_loaded = model
        log.info("whisper.cpp listo en 127.0.0.1:%s (modelo %s, %s)", port, model, self._device_label)

    def prepare(self, model: str, on_status=None) -> None:
        self._ensure_server(model, on_status)

    # ---- audio preparation --------------------------------------------------

    def prepare_audio(self, audio_path: Path, work_dir: Path) -> _PreparedAudio:
        work_dir.mkdir(parents=True, exist_ok=True)
        pcm: np.ndarray = decode_pcm16k(audio_path)
        sr = TARGET_SAMPLE_RATE
        duration = len(pcm) / sr
        ranges = plan_chunks(
            pcm,
            sample_rate=sr,
            target_s=max(30.0, float(self.settings.whisper_cpp_chunk_seconds)),
        )
        full_wav = work_dir / "input_16k.wav"
        write_wav(full_wav, pcm, sr)
        chunks: list[_Chunk] = []
        if len(ranges) <= 1:
            chunks.append(_Chunk(path=full_wav, start_s=0.0, end_s=duration))
        else:
            for index, (start, end) in enumerate(ranges):
                chunk_file = work_dir / f"chunk_{index:03d}.wav"
                write_wav(chunk_file, pcm[start:end], sr)
                chunks.append(_Chunk(path=chunk_file, start_s=start / sr, end_s=end / sr))
        return _PreparedAudio(chunks=chunks, duration=duration)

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
        if not isinstance(prepared_audio, _PreparedAudio):
            raise EngineError("Audio no preparado para whisper.cpp.")
        proc = self._proc
        port = self._port
        if proc is None or proc.poll() is not None or port is None or self._model_loaded != model:
            raise EngineError("El servidor whisper.cpp no está en ejecución.")

        from ..languages import normalize_language_code

        chunks = prepared_audio.chunks
        total = len(chunks)
        segments: list[SegmentData] = []
        auto_detect = language in (None, "", "auto")
        detected = None if auto_detect else normalize_language_code(language)
        probability: float | None = None
        beam = min(8, max(2, int(self.settings.beam_size or 5)))
        timeout = httpx.Timeout(
            connect=10.0, read=float(self.settings.whisper_cpp_timeout), write=120.0, pool=10.0
        )
        url = f"http://127.0.0.1:{port}/inference"

        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                for index, chunk in enumerate(chunks):
                    if cb.is_cancelled():
                        raise JobCancelled()

                    def report(pct: int, index: int = index) -> None:
                        cb.on_progress(min(1.0, (index + pct / 100.0) / total))

                    self._progress_cb = report
                    data = {
                        "response_format": "verbose_json",
                        "language": detected or "auto",
                        "translate": "true" if task == "translate" else "false",
                        "max_len": str(self.settings.whisper_cpp_max_len),
                        "split_on_word": "true",
                        "beam_size": str(beam),
                    }
                    payload = chunk.path.read_bytes()
                    try:
                        response = client.post(
                            url,
                            files={"file": (chunk.path.name, payload, "audio/wav")},
                            data=data,
                        )
                    except httpx.HTTPError as exc:
                        if cb.is_cancelled():
                            raise JobCancelled() from exc
                        self._stop_server()
                        raise EngineError(f"El motor whisper.cpp dejó de responder: {exc}") from exc
                    if response.status_code != 200:
                        body = response.text.strip()[:300]
                        raise EngineError(f"whisper.cpp devolvió un error ({response.status_code}): {body}")
                    try:
                        result = response.json()
                    except ValueError as exc:
                        raise EngineError("whisper.cpp devolvió una respuesta no válida.") from exc

                    # whisper.cpp returns the language as an English name ("spanish")
                    # or as a code ("es") depending on the build; normalise to codes.
                    lang_code = normalize_language_code(result.get("language"))
                    if task == "transcribe":
                        if not detected and lang_code:
                            detected = lang_code
                        if probability is None and index == 0 and auto_detect:
                            det = normalize_language_code(result.get("detected_language"))
                            prob = result.get("detected_language_probability")
                            if det and (not lang_code or det == lang_code) and isinstance(prob, (int, float)):
                                probability = float(prob)
                    for raw in result.get("segments") or []:
                        text = str(raw.get("text", "")).strip()
                        if not text:
                            continue
                        try:
                            start = chunk.start_s + float(raw.get("start", 0.0))
                            end = chunk.start_s + float(raw.get("end", 0.0))
                        except (TypeError, ValueError):
                            continue
                        end = max(end, start)
                        item = SegmentData(start=round(start, 3), end=round(end, 3), text=text)
                        segments.append(item)
                        cb.on_segment(item)
                    cb.on_progress((index + 1) / total)
        except JobCancelled:
            raise
        finally:
            self._progress_cb = None

        if not detected:
            detected = "en"
        cb.on_progress(1.0)
        return TranscriptionResult(
            language=detected,
            language_probability=probability,
            segments=segments,
            duration=prepared_audio.duration,
        )

    def interrupt(self) -> None:
        self._stop_server()

    def close(self) -> None:
        self._stop_server()
