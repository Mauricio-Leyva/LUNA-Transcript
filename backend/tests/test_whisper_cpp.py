from __future__ import annotations

import shutil
from pathlib import Path

from luna.config import Settings
from luna.engines.whisper_cpp import (
    MODEL_FILES,
    candidate_binaries,
    find_whisper_server,
    parse_backend,
    rocm_runtime_env,
)

ROCM_HELP = """
ggml_cuda_init: found 1 ROCm devices (Total VRAM: 16304 MiB):
  Device 0: AMD Radeon RX 9060 XT, gfx1200 (0x1200), VMM: no, Wave Size: 32, VRAM: 16304 MiB
load_backend: loaded ROCm backend from C:\\Users\\x\\.unsloth\\whisper.cpp\\build\\bin\\Release\\ggml-hip.dll
load_backend: loaded RPC backend from C:\\Users\\x\\.unsloth\\whisper.cpp\\build\\bin\\Release\\ggml-rpc.dll
load_backend: loaded CPU backend from C:\\Users\\x\\.unsloth\\whisper.cpp\\build\\bin\\Release\\ggml-cpu-haswell.dll
"""

CUDA_HELP = """
ggml_cuda_init: found 1 CUDA devices:
  Device 0: NVIDIA GeForce RTX 4090, compute capability 8.9, VMM: yes
load_backend: loaded CUDA backend from C:\\build\\ggml-cuda.dll
"""

VULKAN_HELP = """
ggml_vulkan: Found 1 Vulkan devices:
ggml_vulkan: 0 = AMD Radeon RX 9060 XT (AMD proprietary driver) | uma: 0 | fp16: 1 | bf16: 0
load_backend: loaded Vulkan backend from C:\\build\\ggml-vulkan.dll
"""

CPU_HELP = """
usage: whisper-server [options]
  -ng, --no-gpu  [false] do not use gpu
load_backend: loaded CPU backend from C:\\build\\ggml-cpu.dll
"""


def test_parse_backend_rocm():
    kind, label, detail = parse_backend(ROCM_HELP)
    assert kind == "GPU"
    assert label == "GPU · ROCm · AMD Radeon RX 9060 XT"
    assert detail == "AMD Radeon RX 9060 XT"


def test_parse_backend_cuda():
    kind, label, detail = parse_backend(CUDA_HELP)
    assert kind == "GPU"
    assert label == "GPU · CUDA · NVIDIA GeForce RTX 4090"
    assert detail == "NVIDIA GeForce RTX 4090"


def test_parse_backend_vulkan():
    kind, label, _ = parse_backend(VULKAN_HELP)
    assert kind == "GPU"
    assert label.startswith("GPU · Vulkan")


def test_parse_backend_cpu():
    kind, label, detail = parse_backend(CPU_HELP)
    assert kind == "CPU"
    assert label == "CPU · whisper.cpp"
    assert detail


def test_model_mappings_cover_supported_models():
    from luna.config import SUPPORTED_MODELS

    assert set(MODEL_FILES) == set(SUPPORTED_MODELS)


def test_candidate_binaries_prioritises_configured_path(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data", whisper_server=str(tmp_path / "custom" / "whisper-server.exe")
    )
    candidates = candidate_binaries(settings)
    assert candidates[0] == Path(settings.whisper_server)


def test_find_whisper_server_returns_none_when_absent(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    settings = Settings(data_dir=tmp_path / "data")
    assert find_whisper_server(settings) is None


def test_find_whisper_server_finds_binary_in_data_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    settings = Settings(data_dir=tmp_path / "data")
    target = settings.bin_dir / "whisper-gpu" / "whisper-server.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"fake")
    found = find_whisper_server(settings)
    assert found == target.resolve()


def test_rocm_runtime_env_detects_sibling_runtime(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("ROCBLAS_TENSILE_LIBPATH", raising=False)
    monkeypatch.delenv("HIPBLASLT_TENSILE_LIBPATH", raising=False)
    release = tmp_path / "whisper.cpp" / "build" / "bin" / "Release"
    release.mkdir(parents=True)
    binary = release / "whisper-server.exe"
    binary.write_bytes(b"fake")
    llama = tmp_path / "llama.cpp" / "build" / "bin" / "Release"
    rocblas = llama / "rocblas" / "library"
    rocblas.mkdir(parents=True)
    (rocblas / "TensileLibrary_lazy_gfx1200.dat").write_bytes(b"x")
    hip = llama / "hipblaslt" / "library" / "gfx1200"
    hip.mkdir(parents=True)

    env = rocm_runtime_env(binary, ROCM_HELP)
    assert env["ROCBLAS_TENSILE_LIBPATH"] == str(rocblas)
    assert env["HIPBLASLT_TENSILE_LIBPATH"] == str(hip)


def test_rocm_runtime_env_respects_user_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ROCBLAS_TENSILE_LIBPATH", "custom-rocblas")
    monkeypatch.delenv("HIPBLASLT_TENSILE_LIBPATH", raising=False)
    release = tmp_path / "whisper.cpp" / "build" / "bin" / "Release"
    release.mkdir(parents=True)
    binary = release / "whisper-server.exe"
    binary.write_bytes(b"fake")
    llama = tmp_path / "llama.cpp" / "build" / "bin" / "Release"
    (llama / "rocblas" / "library").mkdir(parents=True)
    (llama / "hipblaslt" / "library" / "gfx1200").mkdir(parents=True)

    env = rocm_runtime_env(binary, ROCM_HELP)
    assert "ROCBLAS_TENSILE_LIBPATH" not in env
    assert env["HIPBLASLT_TENSILE_LIBPATH"] == str(llama / "hipblaslt" / "library" / "gfx1200")


def test_rocm_runtime_env_no_runtime_returns_empty(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.delenv("ROCBLAS_TENSILE_LIBPATH", raising=False)
    monkeypatch.delenv("HIPBLASLT_TENSILE_LIBPATH", raising=False)
    binary = tmp_path / "bin" / "whisper-server"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fake")
    assert rocm_runtime_env(binary, "") == {}
