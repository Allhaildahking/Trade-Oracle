"""Frozen, cost-aware walk-forward validation for Alpha Zoo factor strategies."""
# ruff: noqa: E501, B008
from __future__ import annotations

import csv
from datetime import UTC, datetime
import hashlib
import importlib.metadata
import io
import json
import math
import re
from typing import TYPE_CHECKING, Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator

from app.auth import authenticate
from app.core.config import settings
from app.integrations.factor_portfolio_api import _load_engine
from app.storage import connect

if TYPE_CHECKING:
    import pandas as pd

router = APIRouter(prefix="/api/v1/research/factor-strategies", tags=["factor strategy validation"])
_FACTOR_ID = re.compile(r"^[a-z][a-z0-9]+_[a-z0-9_]+$")
paper_router = APIRouter(prefix="/api/v1/paper/strategies", tags=["paper strategies"])


class CostModel(BaseModel):
    commission_bps_per_side: float = Field(default=2.0, ge=0, le=100, allow_inf_nan=False)
    spread_bps_per_side: float = Field(default=3.0, ge=0, le=200, allow_inf_nan=False)
    slippage_bps_per_side: float = Field(default=5.0, ge=0, le=200, allow_inf_nan=False)
    market_impact_bps_per_side: float = Field(default=10.0, ge=0, le=500, allow_inf_nan=False)
    borrow_bps_annual: float = Field(default=300.0, ge=0, le=10000, allow_inf_nan=False)
    max_participation_pct: float = Field(default=1.0, gt=0, le=20, allow_inf_nan=False)


class ValidationGates(BaseModel):
    min_net_return_pct: float = Field(default=0.0, ge=0, le=10000, allow_inf_nan=False)
    min_annualized_sharpe: float = Field(default=0.5, ge=0.5, le=20, allow_inf_nan=False)
    max_drawdown_pct: float = Field(default=25.0, gt=0, le=25, allow_inf_nan=False)
    min_profit_factor: float = Field(default=1.05, ge=1.05, allow_inf_nan=False)
    min_positive_fold_ratio: float = Field(default=0.6, ge=0.6, le=1, allow_inf_nan=False)


class FrozenStrategyImportInput(BaseModel):
    manifest: dict[str, Any]
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    dataset_csv: str = Field(min_length=1, max_length=10_000_000)
    validation: dict[str, Any]


class FactorStrategyRequest(BaseModel):
    factor_ids: list[str] = Field(min_length=1, max_length=10)
    data: dict[str, list[dict[str, Any]]] = Field(min_length=2, max_length=20)
    factor_weights: list[float] | None = None
    long_count: int = Field(default=5, ge=1, le=20)
    short_count: int = Field(default=0, ge=0, le=20)
    max_weight: float = Field(default=0.2, gt=0, le=1, allow_inf_nan=False)
    standardize: bool = True
    optimizer: str = Field(default="equal_volatility", pattern=r"^(equal_volatility|none)$")
    rebalance_every: int = Field(default=5, ge=1, le=20)
    train_bars: int = Field(default=252, ge=60, le=2000)
    test_bars: int = Field(default=63, ge=20, le=252)
    folds: int = Field(default=3, ge=2, le=8)
    starting_capital: float = Field(default=100000.0, gt=0, le=1_000_000_000, allow_inf_nan=False)
    base_currency: str = Field(pattern=r"^[A-Z]{3}$")
    price_basis: Literal["raw", "split_adjusted"]
    currency_consistency_confirmed: bool = False
    point_in_time_universe_confirmed: bool = False
    annualization_bars: int = Field(default=252, ge=1, le=366)
    costs: CostModel = Field(default_factory=CostModel)
    gates: ValidationGates = Field(default_factory=ValidationGates)
    project_id: str | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> FactorStrategyRequest:
        if self.short_count + self.long_count > len(self.data):
            raise ValueError("long_count + short_count cannot exceed the supplied universe")
        if self.short_count and self.long_count < 1:
            raise ValueError("at least one long position is required for long/short")
        if not self.currency_consistency_confirmed:
            raise ValueError("confirm that all instruments and dollar-volume inputs use the declared base currency")
        if not self.point_in_time_universe_confirmed:
            raise ValueError("confirm that historical universe membership is point-in-time correct")
        if self.factor_weights is not None:
            if len(self.factor_weights) != len(self.factor_ids):
                raise ValueError("factor_weights must match factor_ids")
            if not all(math.isfinite(value) for value in self.factor_weights):
                raise ValueError("factor_weights must be finite")
            if sum(abs(value) for value in self.factor_weights) <= 0:
                raise ValueError("factor_weights cannot all be zero")
        if math.ceil(self.test_bars / self.rebalance_every) * self.folds > 150:
            raise ValueError("walk-forward is limited to 150 factor rebalances per request")
        if self.train_bars + self.test_bars * self.folds + 2 > 5000:
            raise ValueError("walk-forward data requirement exceeds 5,000 bars per symbol")
        return self


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _prepare_data(raw: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    import pandas as pd
    frames: dict[str, pd.DataFrame] = {}
    required = {"date", "open", "high", "low", "close", "volume"}
    total = sum(len(rows) for rows in raw.values())
    if total > 50000:
        raise ValueError("total dataset is limited to 50,000 OHLCV bars")
    for symbol, rows in raw.items():
        if not symbol or len(symbol) > 32 or not all(ch.isalnum() or ch in ".^=_-/" for ch in symbol):
            raise ValueError(f"invalid symbol code: {symbol!r}")
        if not 60 <= len(rows) <= 5000:
            raise ValueError(f"{symbol} needs 60 to 5,000 daily bars")
        frame = pd.DataFrame(rows)
        if not required.issubset(frame.columns):
            raise ValueError(f"{symbol} is missing required OHLCV columns")
        frame["date"] = pd.to_datetime(frame["date"], utc=True, errors="raise")
        frame = frame.sort_values("date").set_index("date")
        if frame.index.has_duplicates:
            raise ValueError(f"{symbol} contains duplicate timestamps")
        if frame.index.normalize().has_duplicates:
            raise ValueError(f"{symbol} contains more than one bar per UTC day; daily OHLCV data is required")
        for column in ("open", "high", "low", "close", "volume"):
            frame[column] = pd.to_numeric(frame[column], errors="raise")
        values = frame[["open", "high", "low", "close", "volume"]]
        if not values.map(lambda value: math.isfinite(float(value))).all().all():
            raise ValueError(f"{symbol} contains non-finite OHLCV values")
        prices = frame[["open", "high", "low", "close"]]
        if (prices <= 0).any().any() or (frame["volume"] < 0).any():
            raise ValueError(f"{symbol} contains non-positive prices or negative volume")
        if (frame["high"] < frame[["open", "close", "low"]].max(axis=1)).any():
            raise ValueError(f"{symbol} has an invalid high")
        if (frame["low"] > frame[["open", "close", "high"]].min(axis=1)).any():
            raise ValueError(f"{symbol} has an invalid low")
        frames[symbol] = frame[["open", "high", "low", "close", "volume"]]
    first_index = next(iter(frames.values())).index
    if any(not frame.index.equals(first_index) for frame in frames.values()):
        raise ValueError("all symbols must use the same complete daily trading calendar; missing bars are not forward-filled")
    panel = {
        field: pd.DataFrame({symbol: frame[field] for symbol, frame in frames.items()})
        for field in ("open", "high", "low", "close", "volume")
    }
    return frames, panel


def _target_weights(
    panel: dict[str, pd.DataFrame],
    factor_ids: list[str],
    factor_weights: list[float] | None,
    standardize: bool,
    long_count: int,
    short_count: int,
    max_weight: float,
    optimizer: str,
) -> tuple[dict[str, float], dict[str, float]]:
    import pandas as pd
    engine_type = _load_engine()
    try:
        engine = engine_type.from_zoo(factor_ids, weights=factor_weights, standardize=standardize)
        scores = engine.compute_signal(panel)
        latest_date = panel["close"].index[-1]
        latest = scores.loc[latest_date].replace([float("inf"), float("-inf")], float("nan")).dropna().sort_values(ascending=False)
    except Exception as exc:
        raise ValueError(f"Alpha Zoo signal calculation failed: {type(exc).__name__}: {exc}") from exc
    if len(latest) < long_count + short_count:
        raise ValueError("not enough valid Alpha Zoo scores at a walk-forward rebalance date")
    longs = list(latest.head(long_count).index)
    shorts = list(latest.tail(short_count).index) if short_count else []
    if set(longs) & set(shorts):
        raise ValueError("factor ranking produced overlapping long and short selections")
    long_budget = 0.5 if shorts else 1.0
    short_budget = 0.5 if shorts else 0.0

    def side(names: list[str], sign: float, budget: float) -> dict[str, float]:
        if not names:
            return {}
        raw = pd.Series(0.0, index=panel["close"].columns)
        raw.loc[names] = sign
        if optimizer == "equal_volatility" and len(names) > 1:
            from backtest.optimizers.equal_volatility import EqualVolatilityOptimizer
            # The upstream optimizer deliberately uses only returns strictly before
            # the decision date. Earlier position rows are zero; today's signal is
            # the only active row, so no future signal enters the sizing decision.
            positions = pd.DataFrame(0.0, index=panel["close"].index, columns=panel["close"].columns)
            positions.loc[positions.index[-1], names] = sign
            lookback = min(60, len(positions.index) - 1)
            sized = EqualVolatilityOptimizer(lookback=lookback).optimize(
                panel["close"].pct_change(fill_method=None).fillna(0.0),
                positions,
                positions.index,
            ).iloc[-1]
            raw = sized.loc[names].abs()
        total = float(raw.sum())
        if total <= 0:
            raise ValueError("portfolio optimizer returned no usable allocation")
        return {
            str(symbol): math.copysign(min(max_weight, budget * float(weight) / total), sign)
            for symbol, weight in raw.items() if float(weight) > 1e-12
        }

    return side(longs, 1.0, long_budget), side(shorts, -1.0, short_budget)


def _path_metrics(returns: list[float], starting_capital: float, annualization_bars: int) -> dict[str, Any]:
    if not returns:
        raise ValueError("walk-forward fold produced no out-of-sample returns")
    equity = [starting_capital]
    for value in returns:
        next_value = equity[-1] * (1.0 + value)
        if not math.isfinite(next_value) or next_value <= 0:
            raise ValueError("strategy equity reached zero or became non-finite")
        equity.append(next_value)
    peak = equity[0]
    drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak)
    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / max(1, len(returns) - 1)
    std = math.sqrt(variance)
    sharpe = mean / std * math.sqrt(annualization_bars) if std > 1e-12 else 0.0
    gains = sum(value for value in returns if value > 0)
    losses = abs(sum(value for value in returns if value < 0))
    profit_factor = gains / losses if losses > 1e-15 else None
    total_return = equity[-1] / starting_capital - 1.0
    cagr = (equity[-1] / starting_capital) ** (annualization_bars / len(returns)) - 1.0
    return {
        "observations": len(returns),
        "starting_equity": round(starting_capital, 8),
        "ending_equity": round(equity[-1], 8),
        "net_return_pct": round(total_return * 100, 8),
        "cagr_pct": round(cagr * 100, 8),
        "annualized_sharpe": round(sharpe, 8),
        "max_drawdown_pct": round(drawdown * 100, 8),
        "profit_factor": round(profit_factor, 8) if profit_factor is not None else None,
        "positive_day_pct": round(sum(value > 0 for value in returns) / len(returns) * 100, 4),
    }


def _run_walk_forward(
    body: FactorStrategyRequest,
    panel: dict[str, pd.DataFrame],
) -> dict[str, Any]:
    close, volume = panel["close"], panel["volume"]
    dates = close.index
    cost = body.costs
    all_returns: list[float] = []
    folds: list[dict[str, Any]] = []
    total_costs = {key: 0.0 for key in ("commission", "spread", "slippage", "market_impact", "borrow")}
    total_turnover = 0.0
    total_rebalances = 0
    benchmark_returns: list[float] = []

    for fold_number in range(body.folds):
        test_start = body.train_bars + fold_number * body.test_bars
        test_end = test_start + body.test_bars
        current_weights: dict[str, float] = {}
        equity = body.starting_capital
        fold_returns: list[float] = []
        fold_turnover = 0.0
        fold_costs = {key: 0.0 for key in total_costs}
        fold_rebalances = 0
        benchmark_weights = {symbol: 1.0 / len(close.columns) for symbol in close.columns}
        last_rebalance = -10**9

        for index in range(test_start, test_end):
            equity_at_day_start = equity
            if index - last_rebalance >= body.rebalance_every:
                prefix = {key: frame.iloc[: index + 1].copy() for key, frame in panel.items()}
                longs, shorts = _target_weights(
                    prefix, body.factor_ids, body.factor_weights, body.standardize,
                    body.long_count, body.short_count, body.max_weight, body.optimizer,
                )
                target = {**longs, **shorts}
                turnover_by_symbol = {
                    symbol: abs(target.get(symbol, 0.0) - current_weights.get(symbol, 0.0))
                    for symbol in set(target) | set(current_weights)
                }
                transaction_cost = 0.0
                for symbol, delta in turnover_by_symbol.items():
                    if delta <= 1e-12:
                        continue
                    notional = delta * equity
                    dollar_volume = float(close.iloc[index][symbol] * volume.iloc[index][symbol])
                    if dollar_volume <= 0:
                        raise ValueError(f"{symbol} has no dollar volume on {dates[index].date()}; cannot model execution")
                    participation_pct = notional / dollar_volume * 100.0
                    if participation_pct > cost.max_participation_pct + 1e-9:
                        raise ValueError(
                            f"{symbol} order on {dates[index].date()} would use {participation_pct:.4f}% "
                            f"of daily dollar volume, above the frozen {cost.max_participation_pct:.4f}% cap"
                        )
                    impact = cost.market_impact_bps_per_side * math.sqrt(
                        max(0.0, participation_pct / cost.max_participation_pct)
                    )
                    components = {
                        "commission": cost.commission_bps_per_side,
                        "spread": cost.spread_bps_per_side,
                        "slippage": cost.slippage_bps_per_side,
                        "market_impact": impact,
                    }
                    for key, bps in components.items():
                        amount = notional * bps / 10000.0
                        fold_costs[key] += amount
                        total_costs[key] += amount
                        transaction_cost += amount
                    fold_turnover += notional
                    total_turnover += notional
                equity -= transaction_cost
                if equity <= 0:
                    raise ValueError("transaction costs exhausted strategy equity")
                fold_rebalances += 1
                total_rebalances += 1
                current_weights = target
                last_rebalance = index

            # Signal uses data through today's close; orders fill at tomorrow's
            # open. The measured holding return runs next-open to following-open.
            next_returns = panel["open"].iloc[index + 2] / panel["open"].iloc[index + 1] - 1.0
            if not all(math.isfinite(float(value)) for value in next_returns.values):
                raise ValueError(f"non-finite next-session return after {dates[index].date()}")
            gross_return = sum(weight * float(next_returns[symbol]) for symbol, weight in current_weights.items())
            short_exposure = sum(abs(weight) for weight in current_weights.values() if weight < 0)
            borrow_amount = equity * short_exposure * cost.borrow_bps_annual / 10000.0 / body.annualization_bars
            fold_costs["borrow"] += borrow_amount
            total_costs["borrow"] += borrow_amount
            equity = equity * (1.0 + gross_return) - borrow_amount
            if not math.isfinite(equity) or equity <= 0:
                raise ValueError("strategy equity reached zero or became non-finite")
            fold_returns.append(equity / equity_at_day_start - 1.0)

            # Drift holdings with realized returns. The next rebalance trades from
            # these actual post-market weights rather than yesterday's target.
            denominator = 1.0 + gross_return
            if denominator <= 0:
                raise ValueError("portfolio gross return is <= -100%")
            current_weights = {
                symbol: weight * (1.0 + float(next_returns[symbol])) / denominator
                for symbol, weight in current_weights.items()
            }
            benchmark_gross = sum(
                weight * float(next_returns[symbol]) for symbol, weight in benchmark_weights.items()
            )
            benchmark_returns.append(benchmark_gross)
            benchmark_denominator = 1.0 + benchmark_gross
            if benchmark_denominator <= 0:
                raise ValueError("equal-weight benchmark equity reached zero")
            benchmark_weights = {
                symbol: weight * (1.0 + float(next_returns[symbol])) / benchmark_denominator
                for symbol, weight in benchmark_weights.items()
            }

        metrics = _path_metrics(fold_returns, body.starting_capital, body.annualization_bars)
        metrics.update({
            "fold": fold_number + 1,
            "train_start": dates[0].date().isoformat(),
            "train_end": dates[test_start - 1].date().isoformat(),
            "test_start": dates[test_start + 1].date().isoformat(),
            "test_end": dates[test_end + 1].date().isoformat(),
            "turnover_multiple": round(fold_turnover / body.starting_capital, 8),
            "rebalance_count": fold_rebalances,
            "costs": {key: round(value, 8) for key, value in fold_costs.items()},
            "total_cost": round(sum(fold_costs.values()), 8),
        })
        folds.append(metrics)
        all_returns.extend(fold_returns)

    overall = _path_metrics(all_returns, body.starting_capital, body.annualization_bars)
    benchmark = _path_metrics(benchmark_returns, body.starting_capital, body.annualization_bars)
    positive_ratio = sum(item["net_return_pct"] > 0 for item in folds) / len(folds)
    gates = {
        "net_return": overall["net_return_pct"] >= body.gates.min_net_return_pct,
        "annualized_sharpe": overall["annualized_sharpe"] >= body.gates.min_annualized_sharpe,
        "max_drawdown": overall["max_drawdown_pct"] <= body.gates.max_drawdown_pct,
        "profit_factor": overall["profit_factor"] is not None and overall["profit_factor"] >= body.gates.min_profit_factor,
        "positive_fold_ratio": positive_ratio >= body.gates.min_positive_fold_ratio,
    }
    overall.update({
        "benchmark": {
            "name": "equal-weight buy-and-hold universe, gross of costs; reinitialized each fold",
            "net_return_pct": benchmark["net_return_pct"],
            "annualized_sharpe": benchmark["annualized_sharpe"],
            "max_drawdown_pct": benchmark["max_drawdown_pct"],
        },
        "positive_fold_ratio": round(positive_ratio, 4),
        "folds": folds,
        "costs": {key: round(value, 8) for key, value in total_costs.items()},
        "total_cost": round(sum(total_costs.values()), 8),
        "total_cost_pct_of_starting_capital": round(sum(total_costs.values()) / (body.starting_capital * body.folds) * 100.0, 8),
        "total_turnover_notional": round(total_turnover, 8),
        "turnover_multiple": round(total_turnover / (body.starting_capital * body.folds), 8),
        "rebalance_count": total_rebalances,
        "gates": gates,
        "paper_ready": all(gates.values()),
        "gate_failures": [key for key, passed in gates.items() if not passed],
    })
    return overall


@router.post("", status_code=201)
def freeze_and_validate_strategy(
    body: FactorStrategyRequest,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Freeze all strategy inputs, run chronological OOS folds, and persist the evidence."""
    if not settings.vibe_trading_enabled:
        raise HTTPException(503, "Enable VIBE_TRADING_ENABLED to validate Vibe-Trading factor strategies.")
    if len(set(body.factor_ids)) != len(body.factor_ids) or not all(_FACTOR_ID.fullmatch(item) for item in body.factor_ids):
        raise HTTPException(422, "factor_ids must be distinct valid Alpha Zoo identifiers.")
    if body.project_id:
        with connect() as db:
            if not db.execute(
                "SELECT 1 FROM research_projects WHERE id=? AND user_id=?",
                (body.project_id, user["id"]),
            ).fetchone():
                raise HTTPException(404, "Research project not found.")
    try:
        frames, panel = _prepare_data(body.data)
        required_bars = body.train_bars + body.test_bars * body.folds + 2
        if len(next(iter(frames.values()))) < required_bars:
            raise ValueError(
                f"walk-forward needs at least {required_bars} aligned bars "
                f"(train {body.train_bars} + {body.folds} x test {body.test_bars} + 2 for next-open execution)"
            )
        validation = _run_walk_forward(body, panel)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Walk-forward validation rejected: {exc}") from exc

    normalized_data = {
        symbol: [
            {
                "date": timestamp.isoformat(),
                "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
                "volume": float(row["volume"]),
            }
            for timestamp, row in frame.iterrows()
        ]
        for symbol, frame in frames.items()
    }
    dataset_json = _canonical(normalized_data)
    dataset_sha = _sha256(dataset_json)
    try:
        runtime_version = importlib.metadata.version("vibe-trading-ai")
    except importlib.metadata.PackageNotFoundError as exc:
        raise HTTPException(503, "The pinned Vibe-Trading runtime is not installed.") from exc
    created = datetime.now(UTC).isoformat()
    validation_json = _canonical(validation)
    validation_sha = _sha256(validation_json)
    manifest = {
        "schema_version": "trade-oracle-factor-strategy/v1",
        "strategy_id": str(uuid.uuid4()),
        "created_at": created,
        "project_id": body.project_id,
        "strategy": {
            "factor_ids": body.factor_ids,
            "factor_weights": body.factor_weights,
            "standardize": body.standardize,
            "long_count": body.long_count,
            "short_count": body.short_count,
            "max_weight": body.max_weight,
            "optimizer": body.optimizer,
            "rebalance_every": body.rebalance_every,
        },
        "walk_forward": {
            "method": "expanding warm-up, non-overlapping out-of-sample folds",
            "train_bars": body.train_bars,
            "test_bars": body.test_bars,
            "folds": body.folds,
            "execution_assumption": "signal observed after daily close; fill at next session open; measure next-open to following-open returns",
            "no_parameter_search": True,
        },
        "cost_model": body.costs.model_dump(),
        "acceptance_gates": body.gates.model_dump(),
        "starting_capital": body.starting_capital,
        "base_currency": body.base_currency,
        "price_basis": body.price_basis,
        "currency_consistency_confirmed": body.currency_consistency_confirmed,
        "point_in_time_universe_confirmed": body.point_in_time_universe_confirmed,
        "annualization_bars": body.annualization_bars,
        "universe": list(frames),
        "calendar": {
            "first_bar": next(iter(frames.values())).index[0].isoformat(),
            "last_bar": next(iter(frames.values())).index[-1].isoformat(),
            "bars_per_symbol": len(next(iter(frames.values()))),
            "frequency": "daily",
        },
        "dataset_sha256": dataset_sha,
        "validation_sha256": validation_sha,
        "runtime": {"package": "vibe-trading-ai", "version": runtime_version},
        "engine": {"name": "Trade Oracle causal factor walk-forward", "version": "1.0.0", "git_sha": __import__("os").getenv("TRADE_ORACLE_GIT_SHA", __import__("os").getenv("GITHUB_SHA", "unknown"))},
    }
    manifest_json = _canonical(manifest)
    manifest_sha = _sha256(manifest_json)
    status = "PAPER_READY" if validation["paper_ready"] else "REJECTED"
    manifest_id = manifest["strategy_id"]
    with connect() as db:
        db.execute(
            """INSERT INTO strategy_manifests
            (id,user_id,project_id,manifest_json,dataset_json,dataset_sha256,manifest_sha256,
             validation_json,status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (manifest_id, user["id"], body.project_id, manifest_json, dataset_json,
             dataset_sha, manifest_sha, validation_json, status, created),
        )
    return {
        "id": manifest_id,
        "status": status,
        "manifest": manifest,
        "manifest_sha256": manifest_sha,
        "dataset_sha256": dataset_sha,
        "validation": validation,
        "paper_ready": validation["paper_ready"],
        "execution_authorized": False,
    }


def _read_manifest(row: Any) -> dict[str, Any]:
    manifest_json = row["manifest_json"]
    dataset_json = row["dataset_json"]
    manifest_valid = _sha256(manifest_json) == row["manifest_sha256"]
    dataset_valid = _sha256(dataset_json) == row["dataset_sha256"]
    manifest = json.loads(manifest_json)
    validation = json.loads(row["validation_json"])
    dataset_valid = dataset_valid and manifest.get("dataset_sha256") == row["dataset_sha256"]
    validation_valid = _sha256(row["validation_json"]) == manifest.get("validation_sha256")
    return {
        "id": row["id"],
        "status": row["status"],
        "created_at": row["created_at"],
        "manifest": manifest,
        "manifest_sha256": row["manifest_sha256"],
        "dataset_sha256": row["dataset_sha256"],
        "integrity": {"manifest_valid": manifest_valid, "dataset_valid": dataset_valid, "validation_valid": validation_valid},
        "validation": validation,
        "paper_ready": bool(row["status"] == "PAPER_READY" and manifest_valid and dataset_valid and validation_valid and validation.get("paper_ready")),
        "execution_authorized": False,
    }


@router.get("")
def list_strategy_manifests(user: dict[str, str] = Depends(authenticate)) -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            """SELECT id,status,created_at,manifest_json,dataset_json,dataset_sha256,
            manifest_sha256,validation_json FROM strategy_manifests
            WHERE user_id=? ORDER BY created_at DESC LIMIT 50""",
            (user["id"],),
        ).fetchall()
    return {"items": [_read_manifest(row) for row in rows]}


@router.get("/{manifest_id}")
def get_strategy_manifest(
    manifest_id: str,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    with connect() as db:
        row = db.execute(
            """SELECT id,status,created_at,manifest_json,dataset_json,dataset_sha256,
            manifest_sha256,validation_json FROM strategy_manifests
            WHERE id=? AND user_id=?""",
            (manifest_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Strategy manifest not found.")
    return _read_manifest(row)


@router.get("/{manifest_id}/export/{artifact}")
def export_strategy_artifact(
    manifest_id: str,
    artifact: Literal["manifest", "dataset", "validation"],
    user: dict[str, str] = Depends(authenticate),
) -> Response:
    """Download one integrity-checked frozen strategy artifact."""
    with connect() as db:
        row = db.execute(
            """SELECT id,manifest_json,dataset_json,dataset_sha256,manifest_sha256,
            validation_json FROM strategy_manifests WHERE id=? AND user_id=?""",
            (manifest_id, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Strategy manifest not found.")
    manifest_json = row["manifest_json"]
    dataset_json = row["dataset_json"]
    validation_json = row["validation_json"]
    manifest = json.loads(manifest_json)
    if _sha256(manifest_json) != row["manifest_sha256"]:
        raise HTTPException(409, "Frozen manifest integrity check failed.")
    if _sha256(dataset_json) != row["dataset_sha256"] or manifest.get("dataset_sha256") != row["dataset_sha256"]:
        raise HTTPException(409, "Frozen dataset integrity check failed.")
    if _sha256(validation_json) != manifest.get("validation_sha256"):
        raise HTTPException(409, "Frozen validation report integrity check failed.")
    if artifact == "manifest":
        content = _canonical({"manifest": manifest, "manifest_sha256": row["manifest_sha256"]})
        media_type, extension = "application/json", "json"
    elif artifact == "validation":
        content, media_type, extension = validation_json, "application/json", "json"
    else:
        data = json.loads(dataset_json)
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=["symbol", "date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for symbol, bars in data.items():
            for bar in bars:
                writer.writerow({"symbol": symbol, **bar})
        content, media_type, extension = output.getvalue(), "text/csv; charset=utf-8", "csv"
    filename = f"trade-oracle-{manifest_id}-{artifact}.{extension}"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", status_code=201)
def import_frozen_strategy(
    body: FrozenStrategyImportInput,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Import an exported manifest, its OHLCV CSV and validation evidence."""
    manifest = body.manifest
    if manifest.get("schema_version") != "trade-oracle-factor-strategy/v1":
        raise HTTPException(422, "Unsupported frozen strategy manifest schema.")
    try:
        manifest_id = str(uuid.UUID(str(manifest["strategy_id"])))
        reader = csv.DictReader(io.StringIO(body.dataset_csv))
        required = {"symbol", "date", "open", "high", "low", "close", "volume"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("OHLCV CSV must contain symbol,date,open,high,low,close,volume columns.")
        raw: dict[str, list[dict[str, Any]]] = {}
        for row in reader:
            symbol = row["symbol"].strip()
            if not symbol:
                raise ValueError("OHLCV CSV contains a blank symbol.")
            raw.setdefault(symbol, []).append({
                "date": row["date"],
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
            })
        frames, _ = _prepare_data(raw)
        normalized_data = {
            symbol: [
                {
                    "date": timestamp.isoformat(),
                    "open": float(bar["open"]),
                    "high": float(bar["high"]),
                    "low": float(bar["low"]),
                    "close": float(bar["close"]),
                    "volume": float(bar["volume"]),
                }
                for timestamp, bar in frame.iterrows()
            ]
            for symbol, frame in frames.items()
        }
        if set(normalized_data) != set(manifest.get("universe", [])):
            raise ValueError("Imported OHLCV symbols do not match the frozen universe.")
        calendar = manifest.get("calendar", {})
        first_bar = next(iter(frames.values())).index[0].isoformat()
        last_bar = next(iter(frames.values())).index[-1].isoformat()
        bars_per_symbol = len(next(iter(frames.values())))
        if (
            calendar.get("first_bar") != first_bar
            or calendar.get("last_bar") != last_bar
            or calendar.get("bars_per_symbol") != bars_per_symbol
        ):
            raise ValueError("Imported OHLCV dates or bar count do not match the frozen calendar.")
        dataset_json = _canonical(normalized_data)
        dataset_sha = _sha256(dataset_json)
        if dataset_sha != manifest.get("dataset_sha256"):
            raise ValueError("Imported OHLCV data does not match the manifest dataset hash.")
        validation_json = _canonical(body.validation)
        validation_sha = _sha256(validation_json)
        if validation_sha != manifest.get("validation_sha256"):
            raise ValueError("Imported validation report does not match the manifest hash.")
        manifest_json = _canonical(manifest)
        manifest_sha = _sha256(manifest_json)
        if manifest_sha != body.manifest_sha256:
            raise ValueError("Imported manifest does not match its exported SHA-256.")
        if not isinstance(body.validation.get("paper_ready"), bool):
            raise ValueError("Validation report is missing its paper_ready decision.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Frozen strategy import rejected: {exc}") from exc

    status = "PAPER_READY" if body.validation["paper_ready"] else "REJECTED"
    created = str(manifest.get("created_at") or datetime.now(UTC).isoformat())
    with connect() as db:
        if db.execute("SELECT 1 FROM strategy_manifests WHERE id=?", (manifest_id,)).fetchone():
            raise HTTPException(409, "This frozen strategy already exists in this workspace.")
        db.execute(
            """INSERT INTO strategy_manifests
            (id,user_id,project_id,manifest_json,dataset_json,dataset_sha256,manifest_sha256,
             validation_json,status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (manifest_id, user["id"], None, manifest_json, dataset_json, dataset_sha,
             manifest_sha, validation_json, status, created),
        )
    return {
        "id": manifest_id,
        "status": status,
        "manifest_sha256": manifest_sha,
        "dataset_sha256": dataset_sha,
        "integrity": {"manifest_valid": True, "dataset_valid": True, "validation_valid": True},
        "paper_ready": status == "PAPER_READY",
        "execution_authorized": False,
    }


@router.post("/{manifest_id}/promote-to-paper", status_code=201)
def promote_to_paper(
    manifest_id: str,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Create a paper-strategy record only after a passing, integrity-checked validation."""
    with connect() as db:
        row = db.execute(
            """SELECT id,status,created_at,manifest_json,dataset_json,dataset_sha256,
            manifest_sha256,validation_json FROM strategy_manifests
            WHERE id=? AND user_id=?""",
            (manifest_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Strategy manifest not found.")
        checked = _read_manifest(row)
        if not all(checked["integrity"].values()):
            raise HTTPException(409, "Frozen strategy or dataset hash failed integrity verification.")
        if not checked["paper_ready"]:
            raise HTTPException(409, "Strategy did not pass all frozen out-of-sample acceptance gates.")
        existing = db.execute(
            "SELECT * FROM paper_strategies WHERE manifest_id=? AND user_id=?",
            (manifest_id, user["id"]),
        ).fetchone()
        if existing:
            return {**dict(existing), "already_promoted": True, "execution_authorized": False}
        strategy_id = str(uuid.uuid4())
        created = datetime.now(UTC).isoformat()
        db.execute(
            """INSERT INTO paper_strategies
            (id,user_id,manifest_id,manifest_sha256,status,created_at)
            VALUES(?,?,?,?,?,?)""",
            (strategy_id, user["id"], manifest_id, row["manifest_sha256"], "READY_FOR_PAPER", created),
        )
    return {
        "id": strategy_id,
        "manifest_id": manifest_id,
        "manifest_sha256": row["manifest_sha256"],
        "status": "READY_FOR_PAPER",
        "created_at": created,
        "execution_authorized": False,
        "note": "Promotion creates a paper-strategy record only. It does not generate orders or connect to a broker.",
    }


@paper_router.get("")
def list_paper_strategies(user: dict[str, str] = Depends(authenticate)) -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            """SELECT ps.* FROM paper_strategies ps
            WHERE ps.user_id=? ORDER BY ps.created_at DESC LIMIT 50""",
            (user["id"],),
        ).fetchall()
    return {"items": [dict(row) for row in rows], "execution_authorized": False}
