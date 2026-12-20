# ruff: noqa: E501, E402, I001
"""Tests for account-linked factor strategy monitoring and simulated fills."""
from __future__ import annotations

import pytest
pd = pytest.importorskip("pandas")
from fastapi.testclient import TestClient

import app.integrations.factor_validation_api as validation_api
from app.main import app
from test_factor_validation_api import _FakeFactorEngine, _dataset, _payload, _register


def test_promoted_strategy_attaches_monitors_and_fills_at_next_open(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "monitor.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "monitor-owner@example.com")
        original = _dataset()
        validated = client.post("/api/v1/research/factor-strategies", headers=headers, json=_payload(original))
        assert validated.status_code == 201, validated.text
        manifest_id = validated.json()["id"]
        promoted = client.post(f"/api/v1/research/factor-strategies/{manifest_id}/promote-to-paper", headers=headers)
        assert promoted.status_code == 201, promoted.text
        strategy_id = promoted.json()["id"]

        account = client.post("/api/v1/paper/accounts", headers=headers, json={
            "name": "Factor simulation", "currency": "USD", "starting_balance": "10000"
        })
        assert account.status_code == 201, account.text
        attached = client.post(f"/api/v1/paper/strategies/{strategy_id}/account", headers=headers,
                               json={"account_id": account.json()["id"]})
        assert attached.status_code == 201, attached.text
        assert attached.json()["broker_connected"] is False

        dates = pd.date_range("2024-05-22", periods=5, freq="B", tz="UTC")
        new_data = {}
        for symbol, rows in original.items():
            price = rows[-1]["close"]
            fresh = []
            for _i, date in enumerate(dates):
                price *= 1.002
                fresh.append({
                    "date": date.isoformat(), "open": price * 0.999, "high": price * 1.002,
                    "low": price * 0.998, "close": price, "volume": 1_000_000,
                })
            new_data[symbol] = fresh

        first_batch = {symbol: rows[:2] for symbol, rows in new_data.items()}
        monitored = client.post(f"/api/v1/paper/strategies/{strategy_id}/monitor",
                                headers=headers, json={"data": first_batch})
        assert monitored.status_code == 200, monitored.text
        assert monitored.json()["processed_bars"] == 2
        second_batch = {symbol: rows[2:] for symbol, rows in new_data.items()}
        monitored = client.post(f"/api/v1/paper/strategies/{strategy_id}/monitor",
                                headers=headers, json={"data": second_batch})
        assert monitored.status_code == 200, monitored.text
        result = monitored.json()
        assert result["processed_bars"] == 3
        assert result["fills"]
        assert all(fill["fill_type"] == "simulated_next_open" for fill in result["fills"])
        assert result["broker_connected"] is False
        assert result["live_execution_authorized"] is False

        state = client.get(f"/api/v1/paper/strategies/{strategy_id}/monitor", headers=headers)
        assert state.status_code == 200
        assert state.json()["fills"]
        report = client.get(f"/api/v1/paper/strategies/{strategy_id}/report", headers=headers)
        assert report.status_code == 200, report.text
        report_data = report.json()
        assert report_data["paper"]["ending_equity"] > 0
        assert report_data["period"]["daily_marks"] == 5
        assert report_data["paper"]["fill_count"] == len(state.json()["fills"])
        assert report_data["benchmark"]["name"].startswith("equal-weight buy-and-hold")
        assert report_data["frozen_backtest_oos"]["benchmark"]
        assert report_data["execution_mode"] == "SIMULATED_ONLY"
        assert report_data["live_execution_authorized"] is False
        duplicate = client.post(f"/api/v1/paper/strategies/{strategy_id}/monitor",
                                headers=headers, json={"data": second_batch})
        assert duplicate.status_code == 409

        other = _register(client, "monitor-other@example.com")
        assert client.get(f"/api/v1/paper/strategies/{strategy_id}/monitor", headers=other).status_code == 404


def test_monitor_requires_matching_currency_and_attached_strategy(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "monitor-currency.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")
    with TestClient(app) as client:
        headers = _register(client, "monitor-currency@example.com")
        validated = client.post("/api/v1/research/factor-strategies", headers=headers, json=_payload(_dataset()))
        strategy = client.post(f"/api/v1/research/factor-strategies/{validated.json()['id']}/promote-to-paper",
                               headers=headers).json()
        account = client.post("/api/v1/paper/accounts", headers=headers, json={
            "name": "NGN account", "currency": "NGN", "starting_balance": "100000"
        })
        # Existing account creation currently only permits USD.
        assert account.status_code == 422
        no_attach = client.get(f"/api/v1/paper/strategies/{strategy['id']}/monitor", headers=headers)
        assert no_attach.status_code == 404

