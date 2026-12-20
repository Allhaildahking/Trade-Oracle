"""PostgreSQL-backed HTTP auth and tenant-persistence smoke tests."""

from __future__ import annotations

import os
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.storage import connect, initialize_database


def test_postgres_http_auth_tenant_storage_and_cascade(tmp_path, monkeypatch) -> None:
    if not os.getenv("DATABASE_URL"):
        monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "postgres-smoke.sqlite3"))
    initialize_database()
    email = f"postgres-smoke-{uuid.uuid4().hex}@example.test"
    password = "SmokeTestPassword123"
    second_email = f"postgres-other-{uuid.uuid4().hex}@example.test"

    with TestClient(app) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={"email": email.upper(), "password": password},
        )
        assert registered.status_code == 201, registered.text
        first_user_id = registered.json()["user"]["id"]
        first_headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}

        duplicate = client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password},
        )
        assert duplicate.status_code == 409

        logged_in = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        assert logged_in.status_code == 200, logged_in.text
        login_headers = {"Authorization": f"Bearer {logged_in.json()['access_token']}"}
        me = client.get("/api/v1/auth/me", headers=login_headers)
        assert me.status_code == 200
        assert me.json()["id"] == first_user_id

        project = client.post(
            "/api/v1/research/projects",
            headers=first_headers,
            json={"name": "PostgreSQL smoke test", "description": "Temporary integration test"},
        )
        assert project.status_code == 201, project.text
        project_id = project.json()["id"]

        second = client.post(
            "/api/v1/auth/register",
            json={"email": second_email, "password": password},
        )
        assert second.status_code == 201, second.text
        second_headers = {"Authorization": f"Bearer {second.json()['access_token']}"}
        second_projects = client.get("/api/v1/research/projects", headers=second_headers)
        assert second_projects.status_code == 200
        assert second_projects.json()["items"] == []

        paper_account = client.post(
            "/api/v1/paper/accounts",
            headers=first_headers,
            json={"name": "Postgres paper account", "currency": "USD", "starting_balance": "10000"},
        )
        assert paper_account.status_code == 201, paper_account.text

    with connect() as db:
        row = db.execute(
            "SELECT name FROM research_projects WHERE id=? AND user_id=?",
            (project_id, first_user_id),
        ).fetchone()
        assert row["name"] == "PostgreSQL smoke test"
        second_user_id = second.json()["user"]["id"]
        db.execute(
            "DELETE FROM users WHERE id IN (?,?)",
            (first_user_id, second_user_id),
        )
        assert db.execute(
            "SELECT COUNT(*) AS count FROM sessions WHERE user_id IN (?,?)",
            (first_user_id, second.json()["user"]["id"]),
        ).fetchone()["count"] == 0
        assert db.execute(
            "SELECT COUNT(*) AS count FROM research_projects WHERE user_id=?",
            (first_user_id,),
        ).fetchone()["count"] == 0
