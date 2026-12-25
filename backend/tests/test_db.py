from __future__ import annotations

from pathlib import Path

from luna.db import Database, utc_now


def make_db(tmp_path: Path) -> Database:
    return Database(tmp_path / "test.db")


def new_job(job_id: str = "job1", **overrides):
    job = {
        "id": job_id,
        "filename": "audio.wav",
        "audio_file": f"{job_id}.wav",
        "size_bytes": 123,
        "duration": 2.5,
        "requested_language": "auto",
        "translate": True,
        "model": "small",
        "created_at": utc_now(),
    }
    job.update(overrides)
    return job


def test_create_get_and_serialization(tmp_path: Path):
    db = make_db(tmp_path)
    created = db.create_job(new_job())
    assert created["status"] == "queued"
    assert created["translate"] == 1
    assert created["progress"] == 0.0
    assert db.get_job("missing") is None
    db.close()


def test_update_job_and_unknown_column(tmp_path: Path):
    db = make_db(tmp_path)
    db.create_job(new_job())
    updated = db.update_job("job1", status="processing", progress=0.5, translate=False, language="es")
    assert updated is not None
    assert updated["status"] == "processing"
    assert updated["progress"] == 0.5
    assert updated["translate"] == 0
    assert updated["language"] == "es"
    try:
        db.update_job("job1", nope=1)
    except ValueError as exc:
        assert "nope" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Se esperaba ValueError")
    db.close()


def test_segments_are_ordered_and_deleted_with_job(tmp_path: Path):
    db = make_db(tmp_path)
    db.create_job(new_job())
    db.add_segment("job1", "original", 0, 0.0, 1.0, "Hola")
    db.add_segment("job1", "original", 1, 1.0, 2.0, "Mundo")
    db.add_segment("job1", "translation", 0, 0.0, 2.0, "Hello world")
    original = db.get_segments("job1", "original")
    assert [s["index"] for s in original] == [0, 1]
    assert original[0] == {"index": 0, "start": 0.0, "end": 1.0, "text": "Hola"}
    assert len(db.get_segments("job1", "translation")) == 1
    assert len(db.get_segments("job1")) == 3
    db.clear_segments("job1", "translation")
    assert db.get_segments("job1", "translation") == []
    assert db.delete_job("job1") is True
    assert db.get_job("job1") is None
    assert db.get_segments("job1") == []
    assert db.delete_job("job1") is False
    db.close()


def test_list_count_and_active_count(tmp_path: Path):
    db = make_db(tmp_path)
    db.create_job(new_job("a", created_at="2026-01-01T00:00:00Z"))
    db.create_job(new_job("b", created_at="2026-01-02T00:00:00Z", status="done"))
    db.create_job(new_job("c", created_at="2026-01-03T00:00:00Z", status="processing"))
    db.add_segment("b", "original", 0, 0.0, 1.0, "Hola")
    listed = db.list_jobs()
    assert [row["id"] for row in listed] == ["c", "b", "a"]
    assert listed[1]["segment_count"] == 1
    assert db.count_jobs() == 3
    assert db.count_jobs("done") == 1
    assert db.active_count() == 2
    assert [row["id"] for row in db.list_jobs(limit=1, offset=1)] == ["b"]
    assert [row["id"] for row in db.list_jobs(status="done")] == ["b"]
    db.close()


def test_recover_after_restart(tmp_path: Path):
    db = make_db(tmp_path)
    db.create_job(new_job("q1", status="queued", created_at="2026-01-01T00:00:00Z"))
    db.create_job(new_job("run", status="processing", created_at="2026-01-02T00:00:00Z"))
    db.create_job(new_job("done", status="done", created_at="2026-01-03T00:00:00Z"))
    queued = db.recover_after_restart()
    assert queued == ["q1"]
    interrupted = db.get_job("run")
    assert interrupted["status"] == "error"
    assert interrupted["phase"] == "error"
    assert "reinició" in interrupted["error"]
    assert interrupted["finished_at"]
    assert db.get_job("done")["status"] == "done"
    db.close()
