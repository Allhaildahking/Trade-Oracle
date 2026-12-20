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

def test_portfolio_and_options_analytics_are_saved_per_user(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        response = client.post("/api/v1/auth/register", json={
            "email": "analytics@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        portfolio = client.post("/api/v1/portfolio/analyze", headers=headers, json={"data": {
            "equity": "10000", "base_currency": "USD",
            "positions": [
                {"symbol": "BTC", "side": "LONG", "quantity": "10", "mark_price": "100"},
                {"symbol": "ETH", "side": "SHORT", "quantity": "5", "mark_price": "50"}
            ]
        }})
        assert portfolio.status_code == 200
        assert portfolio.json()["result"]["gross_exposure"] == "1250"
        assert portfolio.json()["result"]["net_exposure"] == "750"
        option = client.post("/api/v1/options/analyze", headers=headers, json={"data": {
            "underlying": "TEST", "option_type": "call", "underlying_price": 100,
            "strike": 100, "days_to_expiry": 365, "implied_volatility": 0.2,
            "risk_free_rate": 0.05
        }})
        assert option.status_code == 200
        assert 10.0 < option.json()["result"]["theoretical_price"] < 11.0
        assert option.json()["result"]["gamma"] > 0
        assert len(client.get("/api/v1/options/snapshots", headers=headers).json()["items"]) == 1


def test_paper_orders_enforce_risk_and_record_realized_pnl(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/register", json={
            "email": "paper@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        account = client.post("/api/v1/paper/accounts", headers=headers, json={
            "name": "Practice", "currency": "USD", "starting_balance": "10000"
        })
        account_id = account.json()["id"]
        rejected = client.post("/api/v1/paper/orders", headers=headers, json={
            "account_id": account_id, "symbol": "XAUUSD", "side": "BUY",
            "quantity": "101", "multiplier": "1", "entry_price": "100",
            "stop_loss": "99", "take_profit": "102"
        })
        assert rejected.status_code == 422
        opened = client.post("/api/v1/paper/orders", headers=headers, json={
            "account_id": account_id, "symbol": "XAUUSD", "side": "BUY",
            "quantity": "50", "multiplier": "1", "entry_price": "100",
            "stop_loss": "99", "take_profit": "102"
        })
        assert opened.status_code == 201
        closed = client.post("/api/v1/paper/orders/" + opened.json()["id"] + "/close",
            headers=headers, json={"exit_price": "102"})
        assert closed.status_code == 200
        assert closed.json()["realized_pnl"] == "100"
        repeated_close = client.post("/api/v1/paper/orders/" + opened.json()["id"] + "/close",
            headers=headers, json={"exit_price": "103"})
        assert repeated_close.status_code == 409
        account_state = client.get("/api/v1/paper/accounts", headers=headers).json()["items"][0]
        assert account_state["current_balance"] == "10100"
        assert account_state["realized_pnl"] == "100"
        unsupported = client.post("/api/v1/paper/accounts", headers=headers, json={
            "name": "Euro", "currency": "EUR", "starting_balance": "1000"
        })
        assert unsupported.status_code == 422


def test_backtest_result_is_persisted_for_authenticated_user(tmp_path, monkeypatch):
    from dataclasses import dataclass
    import app.backtesting.api as backtest_api

    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))

    @dataclass
    class FakeResult:
        instrument: str = "XAUUSD"
        trade_count: int = 0
        net_return_percent: str = "0"

    monkeypatch.setattr(backtest_api, "build_oracle_analyzer", lambda **kwargs: lambda *args: None)
    monkeypatch.setattr(backtest_api, "run_backtest", lambda **kwargs: FakeResult())
    with TestClient(app) as client:
        registered = client.post("/api/v1/auth/register", json={
            "email": "backtest-save@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
        payload = {
            "instrument": "XAUUSD",
            "candles": {"4H": [], "1H": [], "15M": [], "5M": []},
            "symbol_spec": {
                "instrument": "XAUUSD", "trade_tick_size": "0.01",
                "trade_tick_value_loss": "1", "volume_min": "0.01",
                "volume_max": "100", "volume_step": "0.01", "contract_size": "100"
            },
            "pair_bias_history": [{
                "as_of": "2026-01-01T00:00:00+00:00",
                "pair_bias": {
                    "instrument": "XAUUSD", "base": {"currency": "XAU", "score": "1"},
                    "quote": {"currency": "USD", "score": "0"}, "score": "1",
                    "direction": "BUY"
                }
            }],
            "config": {"starting_equity": "10000"}
        }
        result = client.post("/api/v1/backtests", headers=headers, json={"data": payload})
        assert result.status_code == 201
        assert result.json()["result"]["instrument"] == "XAUUSD"
        saved = client.get("/api/v1/backtests", headers=headers)
        assert len(saved.json()["items"]) == 1


def test_specialist_agents_are_research_only_and_persist_reports(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import app.agents.api as agent_api

    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(agent_api, "settings", SimpleNamespace(groq_api_key="test-key"))

    class FakeReasoner:
        def __init__(self, api_key):
            assert api_key == "test-key"

        def complete(self, *, system, user, temperature):
            assert "no browser, shell, file, broker, order, account or execution tools" in system
            assert temperature == 0.1
            return "Risk review: insufficient evidence; paper test first."

    monkeypatch.setattr(agent_api, "GroqReasoner", FakeReasoner)
    with TestClient(app) as client:
        registered = client.post("/api/v1/auth/register", json={
            "email": "agent@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
        result = client.post("/api/v1/agents/risk_reviewer/run", headers=headers, json={
            "context": {"symbol": "XAUUSD", "hypothesis": "breakout continuation"}
        })
        assert result.status_code == 201
        assert result.json()["execution_authorized"] is False
        assert "insufficient evidence" in result.json()["report"]
        artifacts = client.get("/api/v1/research/artifacts", headers=headers).json()["items"]
        assert artifacts[0]["kind"] == "agent_report"


def test_sessions_and_research_survive_api_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as first:
        registered = first.post("/api/v1/auth/register", json={
            "email": "persist@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
        created = first.post("/api/v1/research/projects", headers=headers, json={
            "name": "Persistent project", "description": "must survive restart"
        })
        assert created.status_code == 201
    with TestClient(app) as second:
        assert second.get("/api/v1/auth/me", headers=headers).status_code == 200
        projects = second.get("/api/v1/research/projects", headers=headers).json()["items"]
        assert [item["name"] for item in projects] == ["Persistent project"]


def test_unified_frontend_is_served_by_api(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        page = client.get("/")
        script = client.get("/assets/app.js")
        stylesheet = client.get("/assets/styles.css")
        assert page.status_code == 200
        assert "TRADE ORACLE" in page.text
        assert script.status_code == 200
        assert "api/v1" in script.text
        assert stylesheet.status_code == 200


def test_alpha_bench_jobs_are_authenticated_and_persisted(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import app.integrations.alpha_bench_api as bench_api

    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(bench_api, "settings", SimpleNamespace(
        vibe_trading_enabled=True, vibe_trading_home=""
    ))
    monkeypatch.setattr(bench_api, "inspect_runtime", lambda **kwargs: SimpleNamespace(
        enabled=True, installed=True, executable="/usr/bin/vibe-trading", home=str(tmp_path)
    ))
    monkeypatch.setattr(bench_api, "build_alpha_bench_command", lambda **kwargs: ["vibe-trading"])
    monkeypatch.setattr(bench_api, "_executor", SimpleNamespace(submit=lambda *args: None))
    with TestClient(app) as client:
        assert client.post("/api/v1/research/alpha-bench", json={
            "zoo": "alpha101", "universe": "csi300", "period": "2020-2025"
        }).status_code == 401
        registered = client.post("/api/v1/auth/register", json={
            "email": "bench@example.com", "password": "correct-horse-123"
        })
        headers = {"Authorization": "Bearer " + registered.json()["access_token"]}
        created = client.post("/api/v1/research/alpha-bench", headers=headers, json={
            "zoo": "alpha101", "universe": "csi300", "period": "2020-2025"
        })
        assert created.status_code == 202
        assert created.json()["status"] == "queued"
        jobs = client.get("/api/v1/research/alpha-bench", headers=headers).json()["items"]
        assert len(jobs) == 1
        assert jobs[0]["config"]["strict"] is True
        second_user = client.post("/api/v1/auth/register", json={
            "email": "bench-two@example.com", "password": "correct-horse-456"
        })
        second_headers = {"Authorization": "Bearer " + second_user.json()["access_token"]}
        conflict = client.post("/api/v1/research/alpha-bench", headers=second_headers, json={
            "zoo": "alpha101", "universe": "csi300", "period": "2020-2025"
        })
        assert conflict.status_code == 409


def test_expired_session_is_removed_after_rejection(tmp_path, monkeypatch):
    import hashlib
    from app.storage import connect

    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        registered = client.post("/api/v1/auth/register", json={
            "email": "expired@example.com", "password": "correct-horse-123"
        })
        token = registered.json()["access_token"]
        digest = hashlib.sha256(token.encode()).hexdigest()
        with connect() as db:
            db.execute("UPDATE sessions SET expires_at=? WHERE token_hash=?",
                       ("2000-01-01T00:00:00+00:00", digest))
        assert client.get("/api/v1/auth/me", headers={
            "Authorization": "Bearer " + token
        }).status_code == 401
        with connect() as db:
            assert db.execute("SELECT 1 FROM sessions WHERE token_hash=?", (digest,)).fetchone() is None
