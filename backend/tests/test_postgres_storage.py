"""Live PostgreSQL compatibility smoke tests (run by CI's PostgreSQL service)."""

from __future__ import annotations

import uuid

from fastapi.security import HTTPAuthorizationCredentials

import pytest

from app.auth import authenticate, create_user, issue_session, revoke_session
from app.storage import connect, initialize_database, is_integrity_error


def test_postgres_auth_tenant_storage_and_cascade() -> None:
    initialize_database()
    email = f"postgres-smoke-{uuid.uuid4().hex}@example.test"
    user = create_user(email.upper(), "SmokeTestPassword123")
    token, _ = issue_session(user["id"])

    try:
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials=token,
        )
        assert authenticate(credentials) == {
            "id": user["id"],
            "email": email,
        }

        project_id = str(uuid.uuid4())
        with connect() as db:
            db.execute(
                "INSERT INTO research_projects VALUES(?,?,?,?,?,?)",
                (
                    project_id,
                    user["id"],
                    "PostgreSQL smoke test",
                    "Temporary integration-test row",
                    "2026-12-20T00:00:00+00:00",
                    "2026-12-20T00:00:00+00:00",
                ),
            )
            row = db.execute(
                "SELECT name FROM research_projects WHERE id=? AND user_id=?",
                (project_id, user["id"]),
            ).fetchone()
            assert row["name"] == "PostgreSQL smoke test"

        with pytest.raises(Exception) as duplicate:
            create_user(email, "AnotherSmokePassword123")
        assert is_integrity_error(duplicate.value)

        with connect() as db:
            db.execute("DELETE FROM users WHERE id=?", (user["id"],))
            assert db.execute(
                "SELECT COUNT(*) AS count FROM sessions WHERE user_id=?",
                (user["id"],),
            ).fetchone()["count"] == 0
            assert db.execute(
                "SELECT COUNT(*) AS count FROM research_projects WHERE user_id=?",
                (user["id"],),
            ).fetchone()["count"] == 0
    finally:
        revoke_session(token)
