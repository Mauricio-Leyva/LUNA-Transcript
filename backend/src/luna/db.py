"""SQLite persistence for transcription jobs and their segments.

A single connection guarded by a re-entrant lock keeps things simple and safe:
writes come from the worker thread while reads come from request handlers.
WAL mode lets readers run without blocking the writer.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id                   TEXT PRIMARY KEY,
    filename             TEXT NOT NULL,
    audio_file           TEXT NOT NULL,
    size_bytes           INTEGER NOT NULL DEFAULT 0,
    duration             REAL,
    language             TEXT,
    language_probability REAL,
    requested_language   TEXT NOT NULL DEFAULT 'auto',
    translate            INTEGER NOT NULL DEFAULT 1,
    translation_state    TEXT NOT NULL DEFAULT 'off',
    engine_preference    TEXT NOT NULL DEFAULT 'auto',
    engine               TEXT,
    device               TEXT,
    model                TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'queued',
    phase                TEXT NOT NULL DEFAULT 'queued',
    progress             REAL NOT NULL DEFAULT 0,
    error                TEXT,
    created_at           TEXT NOT NULL,
    started_at           TEXT,
    finished_at          TEXT,
    processing_seconds   REAL
);

CREATE TABLE IF NOT EXISTS segments (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id  TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    phase   TEXT NOT NULL,
    idx     INTEGER NOT NULL,
    start   REAL NOT NULL,
    end     REAL NOT NULL,
    text    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_segments_job ON segments(job_id, phase, idx);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
"""

JOB_COLUMNS: frozenset[str] = frozenset(
    {
        "filename",
        "audio_file",
        "size_bytes",
        "duration",
        "language",
        "language_probability",
        "requested_language",
        "translate",
        "translation_state",
        "engine_preference",
        "engine",
        "device",
        "model",
        "status",
        "phase",
        "progress",
        "error",
        "created_at",
        "started_at",
        "finished_at",
        "processing_seconds",
    }
)


def utc_now() -> str:
    """Current UTC time as an ISO-8601 string with ``Z`` suffix."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- jobs ---------------------------------------------------------------

    def create_job(self, job: dict[str, Any]) -> dict[str, Any]:
        data = {
            "id": job["id"],
            "filename": job["filename"],
            "audio_file": job["audio_file"],
            "size_bytes": job.get("size_bytes", 0),
            "duration": job.get("duration"),
            "requested_language": job.get("requested_language", "auto"),
            "translate": int(bool(job.get("translate", True))),
            "translation_state": job.get("translation_state", "pending"),
            "engine_preference": job.get("engine_preference", "auto"),
            "model": job["model"],
            "status": job.get("status", "queued"),
            "phase": job.get("phase", "queued"),
            "progress": job.get("progress", 0.0),
            "created_at": job.get("created_at") or utc_now(),
        }
        columns = ", ".join(data)
        placeholders = ", ".join(f":{name}" for name in data)
        with self._lock, self._conn:
            self._conn.execute(f"INSERT INTO jobs ({columns}) VALUES ({placeholders})", data)
        return self.get_job(job["id"])  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(self, limit: int = 50, offset: int = 0, status: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT j.*, (SELECT COUNT(*) FROM segments s WHERE s.job_id = j.id AND s.phase = 'original') "
            "AS segment_count FROM jobs j"
        )
        params: list[Any] = []
        if status:
            query += " WHERE j.status = ?"
            params.append(status)
        query += " ORDER BY j.created_at DESC, j.id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def count_jobs(self, status: str | None = None) -> int:
        with self._lock:
            if status:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM jobs WHERE status = ?", (status,)
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()
        return int(row["n"])

    def active_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE status IN ('queued', 'processing')"
            ).fetchone()
        return int(row["n"])

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_job(job_id)
        unknown = set(fields) - JOB_COLUMNS
        if unknown:
            raise ValueError(f"Columnas desconocidas: {sorted(unknown)}")
        if "translate" in fields:
            fields["translate"] = int(bool(fields["translate"]))
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        values = {**fields, "job_id": job_id}
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE jobs SET {assignments} WHERE id = :job_id", values)
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> bool:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            cursor = self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cursor.rowcount > 0

    # ---- segments -----------------------------------------------------------

    def add_segment(self, job_id: str, phase: str, idx: int, start: float, end: float, text: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO segments (job_id, phase, idx, start, end, text) VALUES (?, ?, ?, ?, ?, ?)",
                (job_id, phase, idx, float(start), float(end), text),
            )

    def get_segments(self, job_id: str, phase: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT idx, start, end, text FROM segments WHERE job_id = ?"
        params: list[Any] = [job_id]
        if phase:
            query += " AND phase = ?"
            params.append(phase)
        query += " ORDER BY phase, idx"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "index": int(row["idx"]),
                "start": round(float(row["start"]), 3),
                "end": round(float(row["end"]), 3),
                "text": row["text"],
            }
            for row in rows
        ]

    def clear_segments(self, job_id: str, phase: str | None = None) -> None:
        with self._lock, self._conn:
            if phase:
                self._conn.execute("DELETE FROM segments WHERE job_id = ? AND phase = ?", (job_id, phase))
            else:
                self._conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))

    # ---- lifecycle ----------------------------------------------------------

    def recover_after_restart(self) -> list[str]:
        """Mark jobs interrupted mid-run as failed and return queued ids in order."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET status = 'error', phase = 'error', error = ?, finished_at = ? "
                "WHERE status = 'processing'",
                ("El servidor se reinició durante el procesamiento. Puedes reintentarlo.", utc_now()),
            )
            rows = self._conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at, id"
            ).fetchall()
        return [row["id"] for row in rows]
