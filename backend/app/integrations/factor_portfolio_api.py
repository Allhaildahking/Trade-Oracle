"""Authenticated factor-to-portfolio workflow powered by Vibe-Trading's Alpha Zoo."""
# ruff: noqa: E501, I001, B008
from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from pathlib import Path
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import authenticate
from app.core.config import settings
from app.storage import connect

router = APIRouter(prefix="/api/v1/research/factor-portfolios", tags=["factor portfolios"])
_FACTOR_ID = re.compile(r"^[a-z][a-z0-9]+_[a-z0-9_]+$")


class FactorPortfolioRequest(BaseModel):
    factor_ids: list[str] = Field(min_length=1, max_length=10)
    data: dict[str, list[dict[str, Any]]] = Field(min_length=2, max_length=100)
    factor_weights: list[float] | None = None
    long_count: int = Field(default=10, ge=1, le=50)
    short_count: int = Field(default=0, ge=0, le=50)
    max_weight: float = Field(default=0.10, gt=0, le=1)
    standardize: bool = True
    optimizer: str = Field(default="equal_volatility", pattern=r"^(equal_volatility|none)$")
    project_id: str | None = None


def _load_engine():
    """Load the documented upstream factor engine lazily."""
    try:
        src_spec = importlib.util.find_spec("src")
        if src_spec is None or not src_spec.submodule_search_locations:
            raise ImportError("Vibe-Trading src package is not installed")
        source = Path(next(iter(src_spec.submodule_search_locations))) / "skills" / "multi-factor" / "zoo_signal_engine.py"
        spec = importlib.util.spec_from_file_location("trade_oracle_vibe_zoo_signal_engine", source)
        if spec is None or spec.loader is None:
            raise ImportError("Vibe-Trading Alpha Zoo signal engine file is missing")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module.ZooSignalEngine
    except (ImportError, AttributeError) as exc:
        raise HTTPException(
            503, "Installed Vibe-Trading package is missing its Alpha Zoo factor engine."
        ) from exc


@router.post("", status_code=201)
def build_factor_portfolio(
    body: FactorPortfolioRequest,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Score a cross-section with upstream Alpha Zoo factors and build target weights."""
    if not settings.vibe_trading_enabled:
        raise HTTPException(503, "Enable VIBE_TRADING_ENABLED to use Vibe-Trading factor strategies.")
    if len(set(body.factor_ids)) != len(body.factor_ids) or not all(
        _FACTOR_ID.fullmatch(item) for item in body.factor_ids
    ):
        raise HTTPException(422, "Factor IDs must be distinct valid Alpha Zoo identifiers.")
    if body.short_count and body.short_count + body.long_count > len(body.data):
        raise HTTPException(422, "Long and short selections exceed the supplied universe.")
    if body.factor_weights is not None:
        if len(body.factor_weights) != len(body.factor_ids) or not all(
            math.isfinite(x) for x in body.factor_weights
        ) or sum(abs(x) for x in body.factor_weights) <= 0:
            raise HTTPException(422, "Factor weights must be finite, non-zero and match factor_ids.")
    if body.project_id:
        with connect() as db:
            project = db.execute(
                "SELECT 1 FROM research_projects WHERE id=? AND user_id=?",
                (body.project_id, user["id"]),
            ).fetchone()
        if not project:
            raise HTTPException(404, "Research project not found.")

    try:
        import pandas as pd
    except ImportError as exc:
        raise HTTPException(503, "Install the optional Vibe-Trading runtime to build factor portfolios.") from exc

    total_bars = sum(len(rows) for rows in body.data.values())
    if total_bars > 50000:
        raise HTTPException(413, "Factor portfolio input is limited to 50,000 OHLCV bars in total.")

    data_map: dict[str, pd.DataFrame] = {}
    try:
        for symbol, rows in body.data.items():
            if not re.fullmatch(r"[A-Za-z0-9.^=_-]{1,32}", symbol) or not 30 <= len(rows) <= 5000:
                raise ValueError("Each symbol needs a valid code and 30 to 5,000 OHLCV bars.")
            frame = pd.DataFrame(rows)
            required = {"date", "open", "high", "low", "close", "volume"}
            if not required.issubset(frame.columns):
                raise ValueError(f"{symbol} is missing required OHLCV columns.")
            frame["date"] = pd.to_datetime(frame["date"], utc=True, errors="raise")
            frame = frame.sort_values("date").set_index("date")
            if frame.index.has_duplicates:
                raise ValueError(f"{symbol} contains duplicate bar timestamps.")
            for column in ("open", "high", "low", "close", "volume"):
                frame[column] = pd.to_numeric(frame[column], errors="raise")
            if not frame[list(required - {"date"})].apply(lambda column: column.map(math.isfinite)).all().all():
                raise ValueError(f"{symbol} contains non-finite OHLCV values.")
            if (frame[["open", "high", "low", "close"]] <= 0).any().any() or (frame["volume"] < 0).any():
                raise ValueError(f"{symbol} contains invalid prices or volume.")
            data_map[symbol] = frame[["open", "high", "low", "close", "volume"]]
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(422, f"Invalid market data: {exc}") from exc

    all_dates = sorted(set().union(*(frame.index for frame in data_map.values())))
    panel = {}
    for column in ("open", "high", "low", "close", "volume"):
        panel[column] = pd.DataFrame(
            {symbol: frame[column] for symbol, frame in data_map.items()}
        ).reindex(pd.DatetimeIndex(all_dates))

    engine_type = _load_engine()
    try:
        engine = engine_type.from_zoo(
            body.factor_ids,
            weights=body.factor_weights,
            standardize=body.standardize,
        )
        scores = engine.compute_signal(panel)
    except Exception as exc:
        raise HTTPException(422, f"Alpha Zoo factor calculation failed: {exc}") from exc

    latest_date = scores.index.max()
    latest = scores.loc[latest_date].dropna().sort_values(ascending=False)
    if len(latest) < body.long_count + body.short_count:
        raise HTTPException(422, "Not enough valid factor scores on the latest date.")
    position_panel = pd.DataFrame(0.0, index=scores.index, columns=scores.columns)
    rank_high = scores.rank(axis=1, method="first", ascending=False, na_option="bottom")
    rank_low = scores.rank(axis=1, method="first", ascending=True, na_option="bottom")
    valid = scores.notna()
    position_panel = position_panel.mask((rank_high <= body.long_count) & valid, 1.0)
    if body.short_count:
        short_mask = (rank_low <= body.short_count) & valid & ~position_panel.gt(0)
        position_panel = position_panel.mask(short_mask, -1.0)

    long_names = list(latest.head(body.long_count).index)
    short_names = list(latest.tail(body.short_count).index) if body.short_count else []
    long_budget = 0.5 if short_names else 1.0
    short_budget = 0.5 if short_names else 0.0
    long_positions = position_panel.clip(lower=0.0)
    short_positions = position_panel.clip(upper=0.0)
    if body.optimizer == "equal_volatility":
        try:
            from backtest.optimizers.equal_volatility import EqualVolatilityOptimizer
        except ImportError as exc:
            raise HTTPException(503, "The installed Vibe-Trading package is missing its portfolio optimizer.") from exc
        lookback = min(60, len(scores.index) - 1)
        long_positions = EqualVolatilityOptimizer(lookback=lookback).optimize(
            panel["close"].pct_change(), long_positions, scores.index
        )
        if body.short_count:
            short_positions = EqualVolatilityOptimizer(lookback=lookback).optimize(
                panel["close"].pct_change(), short_positions, scores.index
            )

    def _side_weights(row: pd.Series, budget: float) -> dict[str, float]:
        active = row[row.abs() > 1e-12]
        total = float(active.abs().sum())
        if total <= 0:
            return {}
        return {
            str(symbol): math.copysign(min(body.max_weight, budget * float(value) / total), float(value))
            for symbol, value in active.items()
        }

    weights = _side_weights(long_positions.loc[latest_date], long_budget)
    if short_names:
        weights.update(_side_weights(short_positions.loc[latest_date], short_budget))
    gross = sum(abs(value) for value in weights.values())
    net = sum(weights.values())
    result = {
        "factor_ids": body.factor_ids,
        "factor_weights": body.factor_weights,
        "as_of": latest_date.isoformat(),
        "universe": list(data_map),
        "scores": {str(k): float(v) for k, v in latest.items()},
        "target_weights": weights,
        "cash_weight": round(1.0 - gross, 10),
        "gross_exposure": gross,
        "net_exposure": net,
        "long_count": len(long_names),
        "short_count": len(short_names),
        "max_weight": body.max_weight,
        "method": "cross-sectional Alpha Zoo composite; capped long/short selection",
        "optimizer": body.optimizer,
        "validation": {
            "point_in_time_fundamentals": "only available if supplied factor inputs are point-in-time safe",
            "transaction_costs": "not included",
            "out_of_sample": "not established by this construction step; run a separate chronological backtest",
            "execution": "target weights only; no broker or paper order is placed",
        },
    }
    artifact_id = str(uuid.uuid4())
    created = datetime.now(UTC).isoformat()
    with connect() as db:
        db.execute(
            "INSERT INTO research_artifacts(id,user_id,project_id,kind,title,payload_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (
                artifact_id, user["id"], body.project_id, "factor_portfolio",
                "Alpha Zoo factor portfolio", json.dumps(result, allow_nan=False), created,
            ),
        )
    return {"id": artifact_id, "created_at": created, "result": result}
