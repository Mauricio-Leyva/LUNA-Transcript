"""Serialization helpers shared by the API and the SSE bus."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def job_summary(row: dict[str, Any], audio_dir: Path) -> dict[str, Any]:
    audio_file = row.get("audio_file") or ""
    data: dict[str, Any] = {
        "id": row["id"],
        "filename": row["filename"],
        "status": row["status"],
        "phase": row["phase"],
        "progress": round(float(row.get("progress") or 0.0), 4),
        "language": row.get("language"),
        "language_probability": row.get("language_probability"),
        "requested_language": row.get("requested_language") or "auto",
        "translate": bool(row.get("translate")),
        "translation_state": row.get("translation_state") or "off",
        "engine": row.get("engine"),
        "engine_preference": row.get("engine_preference") or "auto",
        "device": row.get("device"),
        "model": row.get("model"),
        "duration": row.get("duration"),
        "size_bytes": row.get("size_bytes") or 0,
        "has_audio": bool(audio_file) and (audio_dir / audio_file).is_file(),
        "error": row.get("error"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        "processing_seconds": row.get("processing_seconds"),
    }
    if "segment_count" in row:
        data["segment_count"] = int(row.get("segment_count") or 0)
    return data


def job_detail(
    row: dict[str, Any],
    original: list[dict[str, Any]],
    translation: list[dict[str, Any]],
    audio_dir: Path,
) -> dict[str, Any]:
    data = job_summary(row, audio_dir)
    data["segments"] = original
    data["translation"] = translation
    data["segment_count"] = len(original)
    data["text"] = "\n".join(seg["text"] for seg in original)
    data["translation_text"] = "\n".join(seg["text"] for seg in translation)
    return data
