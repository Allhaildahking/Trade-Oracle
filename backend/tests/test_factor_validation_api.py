# ruff: noqa: E402, I001, E501
from __future__ import annotations

import csv
import io
import pytest

pd = pytest.importorskip("pandas")

from fastapi.testclient import TestClient

import app.integrations.factor_validation_api as validation_api
from app.main import app
from app.storage import connect


class _FakeFactorEngine:
    @classmethod
    def from_zoo(cls, factor_ids, weights=None, standardize=True):
        assert factor_ids == ["academic_illiq"]
        return cls()

    def compute_signal(self, panel):
        close = panel["close"]
        # A fixed, deterministic cross-sectional ranking: AAA is selected.
        return pd.DataFrame(
            {symbol: [3.0 - i for _ in range(len(close.index))] for i, symbol in enumerate(close.columns)},
            index=close.index,
        )


def _dataset(bars: int = 102):
    dates = pd.date_range("2024-01-01", periods=bars, freq="B", tz="UTC")
    data = {}
    for symbol, start, drift in (("AAA", 100.0, 1), ("BBB", 80.0, -1), ("CCC", 60.0, -1)):
        price = start
        rows = []
        for i, date in enumerate(dates):
            if symbol == "AAA":
                price *= 1.004 if i % 2 else 0.998
            elif symbol == "BBB":
                price *= 1.001 if i % 2 else 0.9995
            else:
                price *= 0.999 if drift < 0 else 1.001
            rows.append({
                "date": date.isoformat(),
                "open": price * 0.999,
                "high": price * 1.002,
                "low": price * 0.998,
                "close": price,
                "volume": 1_000_000,
            })
        data[symbol] = rows
    return data


def _register(client, email):
    response = client.post("/api/v1/auth/register", json={
        "email": email, "password": "correct-horse-123"
    })
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def _payload(data):
    return {
        "factor_ids": ["academic_illiq"],
        "data": data,
        "long_count": 2,
        "short_count": 0,
        "max_weight": 0.7,
        "optimizer": "equal_volatility",
        "rebalance_every": 5,
        "train_bars": 60,
        "test_bars": 20,
        "folds": 2,
        "starting_capital": 10000,
        "base_currency": "USD",
        "price_basis": "split_adjusted",
        "currency_consistency_confirmed": True,
        "point_in_time_universe_confirmed": True,
        "costs": {
            "commission_bps_per_side": 1,
            "spread_bps_per_side": 1,
            "slippage_bps_per_side": 1,
            "market_impact_bps_per_side": 1,
            "borrow_bps_annual": 0,
            "max_participation_pct": 1,
        },
        "gates": {
            "min_net_return_pct": 0,
            "min_annualized_sharpe": 0.5,
            "max_drawdown_pct": 25,
            "min_profit_factor": 1.05,
            "min_positive_fold_ratio": 0.6,
        },
    }


def test_frozen_walk_forward_manifest_integrity_and_paper_promotion(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        owner = _register(client, "strategy-owner@example.com")
        other = _register(client, "strategy-other@example.com")
        response = client.post(
            "/api/v1/research/factor-strategies",
            headers=owner,
            json=_payload(_dataset()),
        )
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["manifest"]["schema_version"] == "trade-oracle-factor-strategy/v1"
        assert result["manifest"]["dataset_sha256"] == result["dataset_sha256"]
        assert result["manifest"]["validation_sha256"]
        assert result["validation"]["rebalance_count"] > 0
        assert result["validation"]["total_cost"] > 0
        assert result["validation"]["total_turnover_notional"] > 0
        assert result["validation"]["turnover_multiple"] == pytest.approx(
            result["validation"]["total_turnover_notional"] / (10000 * 2)
        )
        assert len(result["validation"]["folds"]) == 2
        assert result["execution_authorized"] is False

        detail = client.get(
            f"/api/v1/research/factor-strategies/{result['id']}", headers=owner
        )
        assert detail.status_code == 200
        assert all(detail.json()["integrity"].values())
        assert detail.json()["paper_ready"] is True
        assert client.get(
            f"/api/v1/research/factor-strategies/{result['id']}", headers=other
        ).status_code == 404

        promoted = client.post(
            f"/api/v1/research/factor-strategies/{result['id']}/promote-to-paper",
            headers=owner,
        )
        assert promoted.status_code == 201, promoted.text
        assert promoted.json()["status"] == "READY_FOR_PAPER"
        assert promoted.json()["execution_authorized"] is False
        paper = client.get("/api/v1/paper/strategies", headers=owner)
        assert len(paper.json()["items"]) == 1
        assert client.get("/api/v1/paper/strategies", headers=other).json()["items"] == []


def test_frozen_dataset_tampering_blocks_paper_promotion(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "strategy-tamper@example.com")
        response = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=_payload(_dataset()),
        )
        assert response.status_code == 201, response.text
        manifest_id = response.json()["id"]
        with connect() as db:
            db.execute(
                "UPDATE strategy_manifests SET dataset_json=? WHERE id=?",
                ('{"tampered":true}', manifest_id),
            )
        detail = client.get(
            f"/api/v1/research/factor-strategies/{manifest_id}", headers=headers
        )
        assert detail.status_code == 200
        assert detail.json()["integrity"]["dataset_valid"] is False
        assert detail.json()["paper_ready"] is False
        promoted = client.post(
            f"/api/v1/research/factor-strategies/{manifest_id}/promote-to-paper",
            headers=headers,
        )
        assert promoted.status_code == 409


def test_walk_forward_costs_are_included_in_oos_returns(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "strategy-costs@example.com")
        data = _dataset()
        low_cost = _payload(data)
        high_cost = _payload(data)
        for key in ("commission_bps_per_side", "spread_bps_per_side", "slippage_bps_per_side", "market_impact_bps_per_side"):
            high_cost["costs"][key] = 50
        first = client.post("/api/v1/research/factor-strategies", headers=headers, json=low_cost)
        second = client.post("/api/v1/research/factor-strategies", headers=headers, json=high_cost)
        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert second.json()["validation"]["net_return_pct"] < first.json()["validation"]["net_return_pct"]
        assert first.json()["manifest_sha256"] != second.json()["manifest_sha256"]



def test_validation_cannot_weaken_paper_gates_or_skip_universe_attestation(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    with TestClient(app) as client:
        headers = _register(client, "strategy-gates@example.com")
        weakened_gate = _payload(_dataset())
        weakened_gate["gates"]["min_profit_factor"] = 1.0
        response = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=weakened_gate,
        )
        assert response.status_code == 422

        missing_attestation = _payload(_dataset())
        missing_attestation["point_in_time_universe_confirmed"] = False
        response = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=missing_attestation,
        )
        assert response.status_code == 422


def test_frozen_strategy_artifacts_are_downloadable_and_integrity_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "strategy-export@example.com")
        created = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=_payload(_dataset()),
        )
        assert created.status_code == 201, created.text
        manifest_id = created.json()["id"]

        manifest = client.get(
            f"/api/v1/research/factor-strategies/{manifest_id}/export/manifest",
            headers=headers,
        )
        assert manifest.status_code == 200
        assert manifest.headers["content-type"].startswith("application/json")
        assert "attachment" in manifest.headers["content-disposition"]
        assert manifest.json()["manifest"]["dataset_sha256"] == created.json()["dataset_sha256"]
        assert manifest.json()["manifest_sha256"] == created.json()["manifest_sha256"]

        validation = client.get(
            f"/api/v1/research/factor-strategies/{manifest_id}/export/validation",
            headers=headers,
        )
        assert validation.status_code == 200
        assert validation.json()["folds"]

        dataset = client.get(
            f"/api/v1/research/factor-strategies/{manifest_id}/export/dataset",
            headers=headers,
        )
        assert dataset.status_code == 200
        assert dataset.headers["content-type"].startswith("text/csv")
        assert "symbol,date,open,high,low,close,volume" in dataset.text
        assert "AAA" in dataset.text

        assert client.get(
            f"/api/v1/research/factor-strategies/{manifest_id}/export/dataset",
            headers=_register(client, "strategy-export-other@example.com"),
        ).status_code == 404


def test_frozen_strategy_import_restores_manifest_dataset_and_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "strategy-import@example.com")
        created = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=_payload(_dataset()),
        )
        assert created.status_code == 201, created.text
        result = created.json()

        output = io.StringIO(newline="")
        writer = csv.DictWriter(
            output,
            fieldnames=["symbol", "date", "open", "high", "low", "close", "volume"],
        )
        writer.writeheader()
        for symbol, bars in _dataset().items():
            for bar in bars:
                writer.writerow({"symbol": symbol, **bar})

        with connect() as db:
            db.execute("DELETE FROM strategy_manifests WHERE id=?", (result["id"],))

        imported = client.post(
            "/api/v1/research/factor-strategies/import",
            headers=headers,
            json={
                "manifest": result["manifest"],
                "manifest_sha256": result["manifest_sha256"],
                "dataset_csv": output.getvalue(),
                "validation": result["validation"],
            },
        )
        assert imported.status_code == 201, imported.text
        assert imported.json()["id"] == result["id"]
        assert imported.json()["paper_ready"] is True
        assert all(imported.json()["integrity"].values())

        detail = client.get(
            f"/api/v1/research/factor-strategies/{result['id']}",
            headers=headers,
        )
        assert detail.status_code == 200
        assert all(detail.json()["integrity"].values())


def test_frozen_strategy_import_rejects_modified_ohlcv_csv(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "oracle.sqlite3"))
    monkeypatch.setattr(validation_api, "settings", type("Settings", (), {"vibe_trading_enabled": True})())
    monkeypatch.setattr(validation_api, "_load_engine", _FakeFactorEngine)
    monkeypatch.setattr(validation_api.importlib.metadata, "version", lambda _: "0.1.21")

    with TestClient(app) as client:
        headers = _register(client, "strategy-import-tamper@example.com")
        created = client.post(
            "/api/v1/research/factor-strategies",
            headers=headers,
            json=_payload(_dataset()),
        )
        assert created.status_code == 201, created.text
        result = created.json()
        output = io.StringIO(newline="")
        writer = csv.DictWriter(
            output,
            fieldnames=["symbol", "date", "open", "high", "low", "close", "volume"],
        )
        writer.writeheader()
        for symbol, bars in _dataset().items():
            for bar in bars:
                changed = dict(bar)
                if symbol == "AAA" and changed["date"] == bars[0]["date"]:
                    changed["close"] += 0.01
                writer.writerow({"symbol": symbol, **changed})

        with connect() as db:
            db.execute("DELETE FROM strategy_manifests WHERE id=?", (result["id"],))
        imported = client.post(
            "/api/v1/research/factor-strategies/import",
            headers=headers,
            json={
                "manifest": result["manifest"],
                "manifest_sha256": result["manifest_sha256"],
                "dataset_csv": output.getvalue(),
                "validation": result["validation"],
            },
        )
        assert imported.status_code == 422
        assert "dataset hash" in imported.json()["detail"].lower()


def test_factor_validation_rejects_intraday_duplicate_utc_days() -> None:
    data = _dataset()
    data["AAA"][1]["date"] = data["AAA"][0]["date"].replace(
        "T00:00:00+00:00", "T12:00:00+00:00"
    )
    with pytest.raises(ValueError, match="one bar per UTC day"):
        validation_api._prepare_data(data)
