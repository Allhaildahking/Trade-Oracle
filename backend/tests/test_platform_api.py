# ruff: noqa: E401, E501, E701, E702, I001, F401, B008
"""Authenticated API persistence and tenant isolation tests."""
from fastapi.testclient import TestClient
from app.main import app


def test_workspace_auth_and_tenant_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        assert client.get("/api/v1/research/projects").status_code == 401
        one = client.post("/api/v1/auth/register", json={
            "email": "one@example.com", "password": "correct-horse-123"
        })
        two = client.post("/api/v1/auth/register", json={
            "email": "two@example.com", "password": "correct-horse-456"
        })
        assert one.status_code == 201
        assert two.status_code == 201
        auth_one = {"Authorization": "Bearer " + one.json()["access_token"]}
        auth_two = {"Authorization": "Bearer " + two.json()["access_token"]}
        project = client.post("/api/v1/research/projects", headers=auth_one, json={
            "name": "Gold research", "description": "XAUUSD"
        })
        assert project.status_code == 201
        assert len(client.get("/api/v1/research/projects", headers=auth_one).json()["items"]) == 1
        assert client.get("/api/v1/research/projects", headers=auth_two).json()["items"] == []
        artifact = client.post("/api/v1/research/artifacts", headers=auth_one, json={
            "kind": "hypothesis", "title": "Continuation", "payload": {"symbol": "XAUUSD"},
            "project_id": project.json()["id"]
        })
        assert artifact.status_code == 201
        assert client.get("/api/v1/research/artifacts", headers=auth_two).json()["items"] == []
        paper = client.post("/api/v1/paper/accounts", headers=auth_one, json={
            "name": "Practice", "currency": "USD", "starting_balance": "10000"
        })
        assert paper.status_code == 201
        assert client.get("/api/v1/paper/accounts", headers=auth_two).json()["items"] == []
        assert client.post("/api/v1/journal", headers=auth_one, json={
            "data": {"title": "Lesson", "note": "Wait for confirmation"}
        }).status_code == 201
        assert client.get("/api/v1/journal", headers=auth_two).json()["items"] == []
        assert client.post("/api/v1/auth/logout", headers=auth_one).json()["success"]
        assert client.get("/api/v1/auth/me", headers=auth_one).status_code == 401


def test_registration_rejects_invalid_password_and_email(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/register", json={
            "email": "bad", "password": "correct-horse-123"
        }).status_code == 422
        assert client.post("/api/v1/auth/register", json={
            "email": "valid@example.com", "password": "letters-only-pass"
        }).status_code == 422

def test_backtest_api_requires_auth_and_valid_input(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        assert client.post("/api/v1/backtests", json={"data": {}}).status_code == 401
        registered = client.post("/api/v1/auth/register", json={
            "email": "backtest@example.com", "password": "correct-horse-789"
        })
        headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
        invalid = client.post("/api/v1/backtests", headers=headers, json={"data": {}})
        assert invalid.status_code == 422
