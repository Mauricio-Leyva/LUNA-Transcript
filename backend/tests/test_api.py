from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from luna.config import Settings
from luna.engines.base import SegmentData
from luna.main import create_app

from .conftest import FakeEngine, FakeEngineManager, make_wav_bytes, upload, wait_for_job


@contextmanager
def build_client(tmp_path: Path, engines: FakeEngineManager, **overrides) -> Iterator[TestClient]:
    options = {
        "data_dir": tmp_path / "data",
        "frontend_dir": tmp_path / "no-frontend",
        "max_upload_mb": 5,
        "max_duration_minutes": 10,
        "max_queue": 10,
        "engine": "auto",
        "model": "small",
        "vad": False,
        "beam_size": 5,
    }
    options.update(overrides)
    settings = Settings(**options)
    settings.ensure_dirs()
    app = create_app(settings)
    app.state.engines = engines
    with TestClient(app) as test_client:
        yield test_client


def gpu_cpu_engines(**gpu_kwargs) -> FakeEngineManager:
    gpu = FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm", **gpu_kwargs)
    cpu = FakeEngine("faster-whisper", "CPU", "CPU · fake int8")
    return FakeEngineManager([cpu, gpu], default="whisper-cpp")


# ---- system -----------------------------------------------------------------


def test_health_security_headers_and_unknown_routes(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"

    missing = client.get("/api/no-existe")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Ruta no encontrada."

    root = client.get("/")
    assert root.status_code == 200
    assert "frontend" in root.json()["message"]


def test_system_info(client: TestClient):
    response = client.get("/api/system")
    assert response.status_code == 200
    data = response.json()
    assert data["default_engine"] == "whisper-cpp"
    assert data["engines"][0]["id"] == "whisper-cpp"
    assert data["engines"][0]["is_default"] is True
    assert data["engines"][0]["device_kind"] == "GPU"
    assert {engine["id"] for engine in data["engines"]} == {"whisper-cpp", "faster-whisper"}
    assert data["default_model"] == "small"
    assert "small" in [model["id"] for model in data["models"]]
    assert {"code": "es", "name": "spanish"} in data["languages"]
    assert data["limits"]["allowed_extensions"][:4] == ["mp3", "m4a", "wav", "flac"]
    assert data["limits"]["max_upload_mb"] == 5
    assert data["keep_audio"] is True


# ---- main flow --------------------------------------------------------------


def test_full_job_flow(client: TestClient, fake_engines: FakeEngineManager):
    created = upload(client, language="auto", translate="true")
    assert created.status_code == 202, created.text
    job = created.json()
    job_id = job["id"]
    assert job["status"] in ("queued", "processing", "done")

    done = wait_for_job(client, job_id)
    assert done["status"] == "done", done
    assert done["phase"] == "done"
    assert done["progress"] == 1.0
    assert done["language"] == "es"
    assert done["language_probability"] == pytest.approx(0.97)
    assert done["engine"] == "whisper-cpp"  # auto picks the GPU engine first
    assert done["engine_preference"] == "auto"
    assert done["device"] == "GPU · fake ROCm"
    assert done["model"] == "small"
    assert done["translation_state"] == "done"
    assert done["error"] is None
    assert done["processing_seconds"] is not None and done["processing_seconds"] >= 0
    assert done["has_audio"] is True
    assert done["duration"] == 2.0
    assert done["size_bytes"] > 0
    assert done["filename"] == "prueba.wav"
    assert [segment["text"] for segment in done["segments"]] == ["Hola mundo.", "Segunda frase de prueba."]
    assert [segment["text"] for segment in done["translation"]] == ["Hello world.", "Second test sentence."]
    assert done["segments"][0] == {"index": 0, "start": 0.0, "end": 1.0, "text": "Hola mundo."}
    assert done["text"] == "Hola mundo.\nSegunda frase de prueba."
    assert done["translation_text"] == "Hello world.\nSecond test sentence."
    assert done["segment_count"] == 2
    gpu = fake_engines.get("whisper-cpp")
    assert gpu is not None and gpu.calls == ["transcribe", "translate"]

    # audio streaming (including Range requests for seeking)
    audio = client.get(f"/api/jobs/{job_id}/audio")
    assert audio.status_code == 200
    assert audio.headers["content-type"] == "audio/wav"
    assert audio.content.startswith(b"RIFF")
    ranged = client.get(f"/api/jobs/{job_id}/audio", headers={"Range": "bytes=0-99"})
    assert ranged.status_code == 206
    assert len(ranged.content) == 100
    assert ranged.headers["content-range"].startswith("bytes 0-99/")

    # history listing
    listing = client.get("/api/jobs")
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert listing.json()["total"] == 1
    assert items[0]["id"] == job_id
    assert items[0]["segment_count"] == 2
    assert "segments" not in items[0]
    assert client.get("/api/jobs", params={"status": "done"}).json()["total"] == 1
    assert client.get("/api/jobs", params={"status": "error"}).json()["total"] == 0
    assert client.get("/api/jobs", params={"status": "raro"}).status_code == 422

    # exports
    txt = client.get(f"/api/jobs/{job_id}/export", params={"format": "txt"})
    assert txt.status_code == 200
    assert txt.text == "Hola mundo.\nSegunda frase de prueba.\n"
    assert "attachment" in txt.headers["content-disposition"]
    assert "filename*=UTF-8''prueba.txt" in txt.headers["content-disposition"]

    srt = client.get(f"/api/jobs/{job_id}/export", params={"format": "srt"})
    assert srt.status_code == 200
    assert "1\n00:00:00,000 --> 00:00:01,000\nHola mundo." in srt.text

    vtt = client.get(f"/api/jobs/{job_id}/export", params={"format": "vtt"})
    assert vtt.status_code == 200
    assert vtt.text.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHola mundo.")

    translation = client.get(f"/api/jobs/{job_id}/export", params={"format": "txt", "variant": "translation"})
    assert translation.status_code == 200
    assert translation.text == "Hello world.\nSecond test sentence.\n"
    assert "prueba.en.txt" in translation.headers["content-disposition"]

    both = client.get(f"/api/jobs/{job_id}/export", params={"format": "txt", "variant": "both"})
    assert both.status_code == 200
    assert "ORIGINAL\n========\nHola mundo." in both.text
    assert "ENGLISH TRANSLATION\n===================\nHello world." in both.text
    assert "prueba.bilingue.txt" in both.headers["content-disposition"]

    assert (
        client.get(f"/api/jobs/{job_id}/export", params={"format": "srt", "variant": "both"}).status_code
        == 422
    )
    assert client.get(f"/api/jobs/{job_id}/export", params={"format": "doc"}).status_code == 422
    assert (
        client.get(f"/api/jobs/{job_id}/export", params={"format": "txt", "variant": "nope"}).status_code
        == 422
    )

    exported = client.get(f"/api/jobs/{job_id}/export", params={"format": "json"})
    assert exported.status_code == 200
    payload = json.loads(exported.text)
    assert payload["id"] == job_id
    assert len(payload["segments"]) == 2
    assert "prueba.json" in exported.headers["content-disposition"]

    # delete
    deleted = client.delete(f"/api/jobs/{job_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.delete(f"/api/jobs/{job_id}").status_code == 404
    assert client.get(f"/api/jobs/{job_id}/audio").status_code == 404
    assert client.get("/api/jobs").json()["total"] == 0
    audio_dir: Path = client.app.state.settings.audio_dir  # type: ignore[attr-defined]
    assert list(audio_dir.iterdir()) == []


def test_forced_engine_language_and_translate_off(tmp_path: Path):
    engines = gpu_cpu_engines()
    with build_client(tmp_path, engines) as client:
        response = upload(client, language="en", translate="false", engine="faster-whisper", model="tiny")
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        done = wait_for_job(client, job_id)
        assert done["status"] == "done"
        assert done["engine"] == "faster-whisper"
        assert done["device"] == "CPU · fake int8"
        assert done["model"] == "tiny"
        assert done["language"] == "en"
        assert done["translation_state"] == "off"
        assert done["translation"] == []
        assert done["segments"]
        cpu = engines.get("faster-whisper")
        assert cpu is not None and cpu.calls == ["transcribe"]
        gpu = engines.get("whisper-cpp")
        assert gpu is not None and gpu.calls == []
        # no translation -> translation export is a conflict
        assert (
            client.get(
                f"/api/jobs/{job_id}/export", params={"format": "txt", "variant": "translation"}
            ).status_code
            == 409
        )
        assert (
            client.get(f"/api/jobs/{job_id}/export", params={"format": "txt", "variant": "both"}).status_code
            == 409
        )
        # retry on a finished job is rejected
        assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409


def test_english_audio_skips_translation(tmp_path: Path):
    engines = FakeEngineManager(
        [
            FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm", language="en"),
            FakeEngine("faster-whisper", "CPU", "CPU · fake int8", language="en"),
        ],
        default="whisper-cpp",
    )
    with build_client(tmp_path, engines) as client:
        response = upload(client, language="auto", translate="true")
        assert response.status_code == 202
        done = wait_for_job(client, response.json()["id"])
        assert done["status"] == "done"
        assert done["language"] == "en"
        assert done["translation_state"] == "skipped"
        assert done["translation"] == []
        assert done["text"] == "Hola mundo.\nSegunda frase de prueba."
        gpu = engines.get("whisper-cpp")
        assert gpu is not None and gpu.calls == ["transcribe"]
        assert (
            client.get(
                f"/api/jobs/{done['id']}/export", params={"format": "txt", "variant": "translation"}
            ).status_code
            == 409
        )


# ---- validation -------------------------------------------------------------


def test_upload_validation_errors(client: TestClient):
    settings: Settings = client.app.state.settings  # type: ignore[attr-defined]

    wrong_type = upload(client, data=b"hola", filename="nota.txt", content_type="text/plain")
    assert wrong_type.status_code == 415
    assert "Formato no admitido" in wrong_type.json()["detail"]

    fake_audio = upload(client, data=b"esto no es audio", filename="falso.wav")
    assert fake_audio.status_code == 422
    assert "audio" in fake_audio.json()["detail"].lower()

    empty = client.post("/api/jobs", files={"file": ("vacio.wav", b"", "audio/wav")})
    assert empty.status_code == 400

    assert upload(client, language="klingon").status_code == 422
    assert upload(client, model="gigante").status_code == 422
    assert upload(client, engine="cloud").status_code == 422
    assert upload(client, translate="quizas").status_code == 422
    assert client.post("/api/jobs").status_code == 422

    # too large (limit is 5 MB in tests)
    big = make_wav_bytes(seconds=170)  # ~5.4 MB
    too_big = upload(client, data=big, filename="grande.wav")
    assert too_big.status_code == 413
    assert "5 MB" in too_big.json()["detail"]

    # nothing was persisted and no orphan files remain
    assert client.get("/api/jobs").json()["total"] == 0
    assert list(settings.audio_dir.iterdir()) == []


def test_duration_limit(tmp_path: Path):
    with build_client(tmp_path, gpu_cpu_engines(), max_upload_mb=20, max_duration_minutes=1) as client:
        response = upload(client, data=make_wav_bytes(seconds=70), filename="largo.wav")
        assert response.status_code == 413
        assert "límite" in response.json()["detail"]
        assert client.get("/api/jobs").json()["total"] == 0


def test_filename_is_sanitized_and_never_used_on_disk(client: TestClient):
    response = upload(client, filename="..\\..\\evil<name>aquí.wav")
    assert response.status_code == 202
    job = response.json()
    assert job["filename"] == "evilnameaquí.wav"
    settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
    audio_files = list(settings.audio_dir.iterdir())
    assert len(audio_files) == 1
    assert audio_files[0].name == f"{job['id']}.wav"
    wait_for_job(client, job["id"])
    exported = client.get(f"/api/jobs/{job['id']}/export", params={"format": "txt"})
    assert exported.status_code == 200
    disposition = exported.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    assert "evilnameaquí.txt" in unquote(disposition)
    assert "\\" not in disposition and "/" not in disposition.split("filename*=")[0]


# ---- queue, failures, retry, cancel -----------------------------------------


def test_queue_limit(tmp_path: Path):
    slow = FakeEngine(
        "whisper-cpp",
        "GPU",
        "GPU · fake ROCm",
        delay=0.15,
        segments=[SegmentData(float(i), float(i + 1), f"Frase {i}") for i in range(4)],
    )
    engines = FakeEngineManager([slow], default="whisper-cpp")
    with build_client(tmp_path, engines, max_queue=1) as client:
        first = upload(client, translate="false")
        assert first.status_code == 202
        second = upload(client, translate="false")
        assert second.status_code == 429
        assert "cola" in second.json()["detail"].lower()
        done = wait_for_job(client, first.json()["id"])
        assert done["status"] == "done"
        third = upload(client, translate="false")
        assert third.status_code == 202
        assert wait_for_job(client, third.json()["id"])["status"] == "done"


def test_failure_then_retry_with_another_engine(tmp_path: Path):
    engines = gpu_cpu_engines(fail_with="La GPU se quedó sin memoria.")
    with build_client(tmp_path, engines) as client:
        response = upload(client, translate="true")
        assert response.status_code == 202
        failed = wait_for_job(client, response.json()["id"])
        assert failed["status"] == "error"
        assert failed["phase"] == "error"
        assert "GPU" in failed["error"]
        assert failed["segments"] == [] and failed["translation"] == []
        assert failed["finished_at"] is not None
        assert failed["has_audio"] is True  # kept so it can be retried
        assert client.get(f"/api/jobs/{failed['id']}/export").status_code == 409
        assert client.get(f"/api/jobs/{failed['id']}/audio").status_code == 200

        # retrying with an unknown engine is rejected and keeps the job intact
        bad = client.post(f"/api/jobs/{failed['id']}/retry", json={"engine": "cloud"})
        assert bad.status_code == 409

        retried = client.post(f"/api/jobs/{failed['id']}/retry", json={"engine": "faster-whisper"})
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "queued"
        assert retried.json()["engine_preference"] == "faster-whisper"
        done = wait_for_job(client, failed["id"])
        assert done["status"] == "done", done
        assert done["engine"] == "faster-whisper"
        assert done["engine_preference"] == "faster-whisper"
        assert done["error"] is None
        assert len(done["segments"]) == 2
        assert done["translation_state"] == "done"


def test_prepare_failure_is_reported(tmp_path: Path):
    engines = gpu_cpu_engines(fail_prepare=True)
    with build_client(tmp_path, engines) as client:
        response = upload(client, translate="false")
        failed = wait_for_job(client, response.json()["id"])
        assert failed["status"] == "error"
        assert failed["error"] == "Fallo simulado al cargar el modelo."


def test_auto_without_available_engines(tmp_path: Path):
    engines = FakeEngineManager([], default=None)
    with build_client(tmp_path, engines) as client:
        # engine validation is skipped for "auto"; the worker reports the problem
        response = upload(client, translate="false")
        assert response.status_code == 202
        failed = wait_for_job(client, response.json()["id"])
        assert failed["status"] == "error"
        assert "motor" in failed["error"].lower()
        assert (
            client.post(f"/api/jobs/{failed['id']}/retry", json={"engine": "faster-whisper"}).status_code
            == 409
        )


def test_cancel_queued_and_processing_then_retry(tmp_path: Path):
    slow = FakeEngine(
        "whisper-cpp",
        "GPU",
        "GPU · fake ROCm",
        delay=0.12,
        segments=[SegmentData(float(i), float(i + 1), f"Frase {i}") for i in range(10)],
    )
    engines = FakeEngineManager([slow], default="whisper-cpp")
    with build_client(tmp_path, engines) as client:
        first = upload(client, translate="false").json()
        # wait until the worker is actually processing the first job
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if client.get(f"/api/jobs/{first['id']}").json()["status"] == "processing":
                break
            time.sleep(0.02)
        second = upload(client, translate="false").json()

        # deleting an active job is a conflict
        conflict = client.delete(f"/api/jobs/{second['id']}")
        assert conflict.status_code == 409

        cancelled_second = client.post(f"/api/jobs/{second['id']}/cancel")
        assert cancelled_second.status_code == 200
        assert cancelled_second.json()["status"] == "cancelled"

        cancelled_first = client.post(f"/api/jobs/{first['id']}/cancel")
        assert cancelled_first.status_code == 200
        final = wait_for_job(client, first["id"], timeout=5)
        assert final["status"] == "cancelled", final
        assert final["segments"] == []
        assert final["has_audio"] is True
        # cancelling a terminal job is a conflict
        assert client.post(f"/api/jobs/{first['id']}/cancel").status_code == 409
        # queued-cancelled jobs never ran
        assert client.get(f"/api/jobs/{second['id']}").json()["segments"] == []

        # cancelled jobs can be retried (fresh run completes)
        retried = client.post(f"/api/jobs/{first['id']}/retry")
        assert retried.status_code == 200
        done = wait_for_job(client, first["id"], timeout=10)
        assert done["status"] == "done"
        assert len(done["segments"]) == 10

        # finished and cancelled jobs can be deleted
        assert client.delete(f"/api/jobs/{second['id']}").status_code == 204
        assert client.delete(f"/api/jobs/{first['id']}").status_code == 204


def test_sse_stream_delivers_snapshot_segments_and_done(tmp_path: Path):
    slow = FakeEngine(
        "whisper-cpp",
        "GPU",
        "GPU · fake ROCm",
        delay=0.06,
        segments=[SegmentData(float(i), float(i + 1), f"Frase {i}") for i in range(4)],
    )
    engines = FakeEngineManager([slow], default="whisper-cpp")
    with build_client(tmp_path, engines) as client:
        job = upload(client, translate="true").json()
        events: list[tuple[str, dict]] = []
        with client.stream("GET", f"/api/jobs/{job['id']}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            event_name = ""
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event_name = line[7:]
                elif line.startswith("data: "):
                    events.append((event_name, json.loads(line[6:])))
            assert event_name == "done" or any(name == "done" for name, _ in events)

        names = [name for name, _ in events]
        assert names[0] == "snapshot"
        assert "segment" in names
        assert "done" in names
        original = [
            data["segment"]["text"]
            for name, data in events
            if name == "segment" and data["phase"] == "original"
        ]
        assert original == ["Frase 0", "Frase 1", "Frase 2", "Frase 3"]
        translations = [
            data["segment"]["text"]
            for name, data in events
            if name == "segment" and data["phase"] == "translation"
        ]
        assert translations == ["Hello world.", "Second test sentence."]
        done_payload = [data for name, data in events if name == "done"][-1]
        assert done_payload["status"] == "done"
        assert len(done_payload["segments"]) == 4
        assert done_payload["translation_state"] == "done"

        # terminal jobs return a single snapshot and close the stream
        terminal_events: list[tuple[str, dict]] = []
        with client.stream("GET", f"/api/jobs/{job['id']}/events") as response:
            event_name = ""
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event_name = line[7:]
                elif line.startswith("data: "):
                    terminal_events.append((event_name, json.loads(line[6:])))
        assert [name for name, _ in terminal_events] == ["snapshot"]
        assert terminal_events[0][1]["status"] == "done"


def test_events_for_unknown_job_and_invalid_json_retry(client: TestClient):
    assert client.get("/api/jobs/nope/events").status_code == 404
    assert client.post("/api/jobs/nope/cancel").status_code == 404
    assert client.post("/api/jobs/nope/retry").status_code == 404
    assert client.delete("/api/jobs/nope").status_code == 404
    assert client.get("/api/jobs/nope/audio").status_code == 404


def test_retry_without_engine_keeps_preference(tmp_path: Path):
    engines = FakeEngineManager(
        [
            FakeEngine("faster-whisper", "CPU", "CPU · fake int8", fail_with="Fallo temporal."),
            FakeEngine("whisper-cpp", "GPU", "GPU · fake ROCm", fail_with="Fallo temporal."),
        ],
        default="whisper-cpp",
    )
    with build_client(tmp_path, engines) as client:
        job = upload(client, translate="false", engine="faster-whisper").json()
        failed = wait_for_job(client, job["id"])
        assert failed["status"] == "error"
        # both fake engines fail; retry without body keeps the engine preference
        response = client.post(f"/api/jobs/{job['id']}/retry")
        assert response.status_code == 200
        assert response.json()["engine_preference"] == "faster-whisper"
        failed_again = wait_for_job(client, job["id"])
        assert failed_again["status"] == "error"
