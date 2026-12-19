"""Authenticated factor-to-portfolio workflow powered by Vibe-Trading's Alpha Zoo."""
# ruff: noqa: E501, I001, B008
from __future__ import annotations

import importlib
import json
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import authenticate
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
    project_id: str | None = None


def _load_engine():
    """Load the documented upstream factor engine lazily."""
    try:
        module = importlib.import_module("src.skills.multi_factor.zoo_signal_engine")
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
    long_names = list(latest.head(body.long_count).index)
    short_names = list(latest.tail(body.short_count).index) if body.short_count else []
    long_budget = 0.5 if short_names else 1.0
    short_budget = 0.5 if short_names else 0.0
    weights: dict[str, float] = {}
    for names, budget, sign in ((long_names, long_budget, 1.0), (short_names, short_budget, -1.0)):
        if not names:
            continue
        per_name = min(body.max_weight, budget / len(names))
        for symbol in names:
            weights[symbol] = sign * per_name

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
        "method": "cross-sectional Alpha Zoo composite; equal-weight capped top/bottom selection",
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
