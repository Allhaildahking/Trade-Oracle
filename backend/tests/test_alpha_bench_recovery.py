"""Tests for recovering Alpha Zoo jobs after an API process restart."""

from __future__ import annotations

import uuid

from app.auth import create_user
from app.integrations.alpha_bench_api import mark_interrupted_jobs
from app.storage import connect, initialize_database


def test_restart_marks_queued_and_running_benchmarks_failed(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "jobs.sqlite3"))
    initialize_database()
    user = create_user(f"restart-{uuid.uuid4().hex}@example.test", "RestartTestPassword123")
    queued_id = str(uuid.uuid4())
    running_id = str(uuid.uuid4())

    with connect() as db:
        for job_id, status, kind in (
            (queued_id, "queued", "alpha_bench"),
            (running_id, "running", "factor_bench"),
        ):
            db.execute(
                """INSERT INTO vibe_research_jobs
                (id,user_id,kind,config_json,status,created_at)
                VALUES(?,?,?,?,?,?)""",
                (job_id, user["id"], kind, "{}", status, "2026-12-20T00:00:00+00:00"),
            )

    mark_interrupted_jobs()

    with connect() as db:
        rows = db.execute(
            "SELECT id,status,stderr,completed_at FROM vibe_research_jobs WHERE user_id=?",
            (user["id"],),
        ).fetchall()

    assert len(rows) == 2
    assert {row["status"] for row in rows} == {"failed"}
    assert all("restart" in row["stderr"].lower() for row in rows)
    assert all(row["completed_at"] for row in rows)
