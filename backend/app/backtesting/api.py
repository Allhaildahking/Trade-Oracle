# ruff: noqa: E501, E701, E702, I001, B008
"""Authenticated HTTP adapter for the existing chronological Oracle backtester."""
from __future__ import annotations
import json
import uuid
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.auth import authenticate
from app.backtesting.engine import BacktestConfig, run_backtest
from app.backtesting.oracle_adapter import build_oracle_analyzer
from app.models.fundamental import CurrencyBias, EconomicEvent, PairBias
from app.models.market import Candle
from app.models.symbol import SymbolSpec
from app.storage import connect

router = APIRouter(prefix="/api/v1/backtests", tags=["backtesting"])
class BacktestRequest(BaseModel):
    data: dict[str, Any]

def _bias(raw: dict[str, Any]) -> PairBias:
    return PairBias(
        instrument=raw["instrument"],
        base=CurrencyBias(raw["base"]["currency"], Decimal(str(raw["base"]["score"])), tuple(raw["base"].get("evidence", []))),
        quote=CurrencyBias(raw["quote"]["currency"], Decimal(str(raw["quote"]["score"])), tuple(raw["quote"].get("evidence", []))),
        score=Decimal(str(raw["score"])), direction=raw["direction"], evidence=tuple(raw.get("evidence", [])),
    )

@router.post("", status_code=201)
def create_backtest(body: BacktestRequest, user: dict[str, str] = Depends(authenticate)) -> dict[str, Any]:
    data = body.data
    try:
        instrument = str(data["instrument"])
        raw_candles = data["candles"]
        if not isinstance(raw_candles, dict):
            raise ValueError("candles must map timeframes to arrays")
        if sum(len(rows) for rows in raw_candles.values()) > 50000 or len(raw_candles.get("5M", [])) > 10000:
            raise ValueError("dataset exceeds the replay API limit")
        candles = {
            timeframe: [Candle(
                instrument=instrument, timeframe=timeframe,
                timestamp=datetime.fromisoformat(row["timestamp"]),
                open=Decimal(str(row["open"])), high=Decimal(str(row["high"])),
                low=Decimal(str(row["low"])), close=Decimal(str(row["close"])),
                volume=Decimal(str(row["volume"])) if row.get("volume") is not None else None,
                bid=Decimal(str(row["bid"])) if row.get("bid") is not None else None,
                ask=Decimal(str(row["ask"])) if row.get("ask") is not None else None,
                source=str(row.get("source", "uploaded_historical_dataset")),
                is_complete=bool(row.get("is_complete", True)),
            ) for row in rows] for timeframe, rows in raw_candles.items()
        }
        spec = data["symbol_spec"]
        symbol = SymbolSpec(
            instrument=spec["instrument"], trade_tick_size=Decimal(str(spec["trade_tick_size"])),
            trade_tick_value_loss=Decimal(str(spec["trade_tick_value_loss"])),
            volume_min=Decimal(str(spec["volume_min"])), volume_max=Decimal(str(spec["volume_max"])),
            volume_step=Decimal(str(spec["volume_step"])), contract_size=Decimal(str(spec["contract_size"])),
        )
        bias_history = sorted(
            [(datetime.fromisoformat(item["as_of"]), _bias(item["pair_bias"])) for item in data["pair_bias_history"]],
            key=lambda item: item[0],
        )
        if not bias_history or bias_history[0][0].tzinfo is None:
            raise ValueError("timezone-aware pair_bias_history is required")
        def bias_at(as_of: datetime) -> PairBias:
            eligible = [value for timestamp, value in bias_history if timestamp <= as_of]
            if not eligible:
                raise ValueError("pair-bias history does not cover a replay timestamp")
            return eligible[-1]
        known_events = []
        for item in data.get("economic_events", []):
            raw = item["event"]
            event = EconomicEvent(
                event_id=raw["event_id"], country=raw["country"], currency=raw["currency"],
                title=raw["title"], timestamp=datetime.fromisoformat(raw["timestamp"]),
                importance=raw["importance"],
                actual=Decimal(str(raw["actual"])) if raw.get("actual") is not None else None,
                forecast=Decimal(str(raw["forecast"])) if raw.get("forecast") is not None else None,
                previous=Decimal(str(raw["previous"])) if raw.get("previous") is not None else None,
                unit=raw.get("unit"), source=raw.get("source", ""),
            )
            known_events.append((datetime.fromisoformat(item["known_at"]), event))
        def events_at(as_of: datetime) -> tuple[EconomicEvent, ...]:
            return tuple(event for known_at, event in known_events if known_at <= as_of)
        raw_config = data["config"]
        values: dict[str, Any] = {"starting_equity": Decimal(str(raw_config["starting_equity"]))}
        for key in (
            "max_risk_per_trade_cash", "risk_above_cash_threshold_percent",
            "cash_risk_balance_threshold", "high_confidence_score_threshold",
            "low_confidence_risk_multiplier", "daily_loss_below_threshold_percent",
            "daily_loss_at_or_above_threshold_percent", "reduced_risk_balance_threshold",
            "commission_per_lot_round_turn", "slippage_ticks_per_side",
        ):
            if key in raw_config:
                values[key] = Decimal(str(raw_config[key]))
        for key in ("max_open_positions", "broker_timezone"):
            if key in raw_config:
                values[key] = raw_config[key]
        config = BacktestConfig(**values)
        analyzer = build_oracle_analyzer(instrument=instrument, pair_bias_at=bias_at, economic_events_at=events_at)
        result = run_backtest(instrument=instrument, candles=candles, symbol_spec=symbol, analyzer=analyzer, config=config)
        encoded = json.dumps(asdict(result), default=str, allow_nan=False, separators=(",", ":"))
        run_id = str(uuid.uuid4())
        created = datetime.now().astimezone().isoformat()
        with connect() as db:
            db.execute(
                "INSERT INTO backtest_runs(id,user_id,engine,config_json,result_json,status,created_at,completed_at) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, user["id"], "trade_oracle", json.dumps(raw_config, default=str), encoded, "completed", created, created),
            )
        return {"id": run_id, "status": "completed", "engine": "trade_oracle", "result": json.loads(encoded)}
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise HTTPException(422, detail=f"Backtest input rejected: {exc}") from exc

@router.get("")
def list_backtests(user: dict[str, str] = Depends(authenticate)) -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            "SELECT id,engine,config_json,status,created_at,completed_at FROM backtest_runs WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
            (user["id"],),
        ).fetchall()
    return {"items": [dict(row) for row in rows]}
