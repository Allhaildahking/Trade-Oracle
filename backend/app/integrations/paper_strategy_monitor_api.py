# ruff: noqa: E501, B008
"""Isolated, long-only/long-short simulated execution for frozen factor manifests.

This ledger never creates broker orders. Signals are computed after the previous
daily close and rebalanced at the next daily open.
"""
from __future__ import annotations

from datetime import UTC, datetime
import json
import math
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import authenticate
from app.integrations.factor_validation_api import _prepare_data, _target_weights
from app.storage import connect

router = APIRouter(prefix="/api/v1/paper/strategies", tags=["paper strategy monitoring"])


class AttachAccountInput(BaseModel):
    account_id: str


class MonitorBarsInput(BaseModel):
    data: dict[str, list[dict[str, Any]]] = Field(min_length=2, max_length=20)


def _manifest_for_strategy(db: Any, strategy_id: str, user_id: str) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    row = db.execute(
        """SELECT ps.*, sm.manifest_json, sm.dataset_json, sm.dataset_sha256,
        sm.manifest_sha256 AS frozen_manifest_sha256, sm.validation_json, sm.status AS manifest_status
        FROM paper_strategies ps JOIN strategy_manifests sm ON sm.id=ps.manifest_id
        WHERE ps.id=? AND ps.user_id=?""",
        (strategy_id, user_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Paper strategy not found.")
    if row["manifest_status"] != "PAPER_READY":
        raise HTTPException(409, "Frozen manifest is not paper eligible.")
    import hashlib
    if row["manifest_sha256"] != row["frozen_manifest_sha256"]:
        raise HTTPException(409, "Paper strategy is not bound to the current frozen manifest hash.")
    if hashlib.sha256(row["manifest_json"].encode()).hexdigest() != row["frozen_manifest_sha256"]:
        raise HTTPException(409, "Frozen manifest integrity check failed.")
    if hashlib.sha256(row["dataset_json"].encode()).hexdigest() != row["dataset_sha256"]:
        raise HTTPException(409, "Frozen dataset integrity check failed.")
    manifest = json.loads(row["manifest_json"])
    validation_json = row["validation_json"]
    if hashlib.sha256(validation_json.encode()).hexdigest() != manifest.get("validation_sha256"):
        raise HTTPException(409, "Frozen validation report integrity check failed.")
    validation = json.loads(validation_json)
    if not validation.get("paper_ready"):
        raise HTTPException(409, "Frozen validation report no longer qualifies for paper monitoring.")
    if manifest.get("dataset_sha256") != row["dataset_sha256"]:
        raise HTTPException(409, "Frozen dataset hash does not match manifest.")
    return row, manifest, json.loads(row["dataset_json"])


@router.post("/{strategy_id}/account", status_code=201)
def attach_paper_account(
    strategy_id: str,
    body: AttachAccountInput,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    with connect() as db:
        row, manifest, dataset = _manifest_for_strategy(db, strategy_id, user["id"])
        account = db.execute(
            "SELECT * FROM paper_accounts WHERE id=? AND user_id=?",
            (body.account_id, user["id"]),
        ).fetchone()
        if account is None:
            raise HTTPException(404, "Paper account not found.")
        if account["currency"] != manifest["base_currency"]:
            raise HTTPException(422, "Paper account currency must match the frozen strategy base currency.")
        existing = db.execute(
            "SELECT * FROM paper_strategy_accounts WHERE paper_strategy_id=? AND user_id=?",
            (strategy_id, user["id"]),
        ).fetchone()
        if existing:
            if existing["account_id"] != body.account_id:
                raise HTTPException(409, "This paper strategy is already attached to another account.")
            return {"id": strategy_id, "account_id": body.account_id, "already_attached": True}
        starting_balance = float(account["starting_balance"])
        benchmark_units = {
            symbol: starting_balance / len(manifest["universe"]) / float(dataset[symbol][-1]["close"])
            for symbol in manifest["universe"]
        }
        state = {
            "cash": starting_balance,
            "positions": {},
            "last_processed_date": manifest["calendar"]["last_bar"],
            "processed_bars": 0,
            "equity": starting_balance,
            "fees_paid": 0.0,
            "realized_pnl": 0.0,
            "benchmark_units": benchmark_units,
            "benchmark_equity": starting_balance,
            "turnover_notional": 0.0,
        }
        db.execute(
            """INSERT INTO paper_strategy_accounts
            (id,user_id,paper_strategy_id,account_id,state_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?)""",
            (str(uuid.uuid4()), user["id"], strategy_id, body.account_id,
             json.dumps(state, sort_keys=True), datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat()),
        )
    return {
        "paper_strategy_id": strategy_id,
        "account_id": body.account_id,
        "status": "MONITORING",
        "seed_equity": state["equity"],
        "execution_mode": "SIMULATED_ONLY",
        "broker_connected": False,
    }


@router.post("/{strategy_id}/monitor")
def monitor_and_simulate(
    strategy_id: str,
    body: MonitorBarsInput,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Consume new daily bars, calculate causal signals, and simulate next-open rebalances."""
    try:
        with connect() as db:
            # Acquire a write/row lock before reading mutable strategy state. This
            # serializes concurrent monitor requests on both PostgreSQL and SQLite.
            db.execute(
                "UPDATE paper_strategy_accounts SET updated_at=updated_at WHERE paper_strategy_id=? AND user_id=?",
                (strategy_id, user["id"]),
            )
            row, manifest, frozen_data = _manifest_for_strategy(db, strategy_id, user["id"])
            linked = db.execute(
                """SELECT psa.*, pa.currency, pa.starting_balance
                FROM paper_strategy_accounts psa JOIN paper_accounts pa ON pa.id=psa.account_id
                WHERE psa.paper_strategy_id=? AND psa.user_id=?""",
                (strategy_id, user["id"]),
            ).fetchone()
            if linked is None:
                raise HTTPException(409, "Attach this strategy to a matching-currency paper account first.")
            if set(body.data) != set(manifest["universe"]):
                raise HTTPException(422, "Monitor data must contain every frozen universe symbol and no extras.")
            state = json.loads(linked["state_json"])
            last_processed = state["last_processed_date"]
            # Keep every accepted bar so later monitor calls can build causal
            # factor histories without requiring the client to resend old data.
            persisted = db.execute(
                "SELECT symbol,bar_json FROM paper_strategy_bars WHERE paper_strategy_id=? AND user_id=?",
                (strategy_id, user["id"]),
            ).fetchall()
            merged: dict[str, list[dict[str, Any]]] = {}
            for symbol in manifest["universe"]:
                by_date = {item["date"]: item for item in frozen_data[symbol]}
                for saved in persisted:
                    if saved["symbol"] == symbol:
                        item = json.loads(saved["bar_json"])
                        by_date[item["date"]] = item
                for item in body.data[symbol]:
                    if item.get("date", "") <= last_processed:
                        raise HTTPException(409, "Monitor input contains a duplicate or stale date; send only bars newer than the last processed date.")
                    if item["date"] in by_date:
                        raise HTTPException(409, "Monitor input contains a duplicate daily bar.")
                    by_date[item["date"]] = item
                merged[symbol] = sorted(by_date.values(), key=lambda item: item["date"])
            _, panel = _prepare_data(merged)
            dates = list(panel["close"].index)
            new_dates = [stamp for stamp in dates if stamp.isoformat() > last_processed]
            if not new_dates:
                raise HTTPException(409, "No new daily bars. Duplicate or stale market data was rejected.")
            if len(new_dates) > 250:
                raise HTTPException(413, "A monitor request is limited to 250 new daily bars.")
            rules = manifest["strategy"]
            costs = manifest["cost_model"]
            fills: list[dict[str, Any]] = []
            equity_marks: list[dict[str, Any]] = []
            for stamp in new_dates:
                index = dates.index(stamp)
                if index < 60:
                    raise HTTPException(422, "At least 60 historical daily bars are required before simulated monitoring.")
                day = stamp.isoformat()
                open_prices = {symbol: float(panel["open"].loc[stamp, symbol]) for symbol in manifest["universe"]}
                close_prices = {symbol: float(panel["close"].loc[stamp, symbol]) for symbol in manifest["universe"]}
                volume_previous = {
                    symbol: float(panel["volume"].iloc[index - 1][symbol]) *
                    float(panel["close"].iloc[index - 1][symbol])
                    for symbol in manifest["universe"]
                }
                cash = float(state["cash"])
                positions = {key: float(value) for key, value in state["positions"].items()}
                prior_equity = float(state["equity"])
                prior_benchmark_equity = float(state.get("benchmark_equity", linked["starting_balance"]))
                daily_turnover = 0.0
                # Mark existing holdings at today's open, then charge daily borrow on shorts.
                equity_open = cash + sum(positions.get(symbol, 0.0) * open_prices[symbol] for symbol in manifest["universe"])
                borrow_fee = sum(
                    abs(qty * open_prices[symbol]) * float(costs["borrow_bps_annual"]) / 10000.0 /
                    int(manifest["annualization_bars"])
                    for symbol, qty in positions.items() if qty < 0
                )
                cash -= borrow_fee
                state["fees_paid"] += borrow_fee
                rebalance_index = int(manifest["calendar"]["bars_per_symbol"]) + int(state["processed_bars"]) + 1
                if rebalance_index % int(rules["rebalance_every"]) == 0:
                    # Signals use data through the prior close only. Today's open is the simulated fill.
                    prefix = {field: frame.iloc[:index].copy() for field, frame in panel.items()}
                    long_weights, short_weights = _target_weights(
                        prefix, rules["factor_ids"], rules.get("factor_weights"),
                        bool(rules["standardize"]), int(rules["long_count"]),
                        int(rules["short_count"]), float(rules["max_weight"]),
                        str(rules["optimizer"]),
                    )
                    target = {**long_weights, **short_weights}
                    gross_target = sum(abs(value) for value in target.values())
                    if gross_target > 1.0000001:
                        raise HTTPException(422, "Frozen strategy target exceeds the 1.0x paper gross-exposure limit.")
                    equity_open = cash + sum(positions.get(symbol, 0.0) * open_prices[symbol] for symbol in manifest["universe"])
                    if equity_open <= 0 or not math.isfinite(equity_open):
                        raise HTTPException(409, "Paper strategy equity is depleted or invalid.")
                    for symbol in manifest["universe"]:
                        old_qty = positions.get(symbol, 0.0)
                        desired_qty = equity_open * float(target.get(symbol, 0.0)) / open_prices[symbol]
                        delta = desired_qty - old_qty
                        notional = abs(delta * open_prices[symbol])
                        if notional <= 1e-8:
                            continue
                        participation = notional / max(volume_previous[symbol], 1e-9)
                        max_participation = float(costs["max_participation_pct"]) / 100.0
                        if participation > max_participation:
                            raise HTTPException(422, f"Simulated order for {symbol} exceeds the frozen prior-day volume participation cap.")
                        impact = float(costs["market_impact_bps_per_side"]) * math.sqrt(
                            participation / max_participation
                        ) if max_participation > 0 else 0.0
                        bps = (
                            float(costs["commission_bps_per_side"]) +
                            float(costs["spread_bps_per_side"]) +
                            float(costs["slippage_bps_per_side"]) + impact
                        )
                        fee = notional * bps / 10000.0
                        daily_turnover += notional
                        # Cash decreases for buys and increases for sells; fees are always charged.
                        cash -= delta * open_prices[symbol] + fee
                        state["fees_paid"] += fee
                        positions[symbol] = desired_qty
                        fills.append({
                            "symbol": symbol, "date": day,
                            "side": "BUY" if delta > 0 else "SELL",
                            "quantity": round(abs(delta), 10),
                            "fill_price": open_prices[symbol],
                            "notional": round(notional, 8),
                            "fee": round(fee, 8),
                            "target_weight": float(target.get(symbol, 0.0)),
                            "fill_type": "simulated_next_open",
                        })
                # Mark to close; no same-day signal uses this close until the next bar.
                equity_close = cash + sum(positions.get(symbol, 0.0) * close_prices[symbol] for symbol in manifest["universe"])
                if not math.isfinite(equity_close) or equity_close <= 0:
                    raise HTTPException(409, "Paper strategy equity is depleted or invalid.")
                benchmark_units = {
                    symbol: float(value)
                    for symbol, value in state.get("benchmark_units", {}).items()
                }
                benchmark_equity = sum(
                    benchmark_units.get(symbol, 0.0) * close_prices[symbol]
                    for symbol in manifest["universe"]
                )
                if not math.isfinite(benchmark_equity) or benchmark_equity <= 0:
                    raise HTTPException(409, "Equal-weight benchmark equity is depleted or invalid.")
                daily_return = equity_close / prior_equity - 1.0 if prior_equity > 0 else 0.0
                benchmark_return = benchmark_equity / prior_benchmark_equity - 1.0 if prior_benchmark_equity > 0 else 0.0
                state.update({
                    "cash": cash,
                    "positions": positions,
                    "last_processed_date": day,
                    "processed_bars": int(state["processed_bars"]) + 1,
                    "equity": equity_close,
                    "benchmark_equity": benchmark_equity,
                    "turnover_notional": float(state.get("turnover_notional", 0.0)) + daily_turnover,
                })
                equity_marks.append({
                    "date": day,
                    "equity": round(equity_close, 8),
                    "cash": round(cash, 8),
                    "fees_paid": round(float(state["fees_paid"]), 8),
                    "benchmark_equity": round(benchmark_equity, 8),
                    "turnover_notional": round(daily_turnover, 8),
                    "daily_return": round(daily_return, 12),
                    "benchmark_return": round(benchmark_return, 12),
                })
            for symbol in manifest["universe"]:
                for item in body.data[symbol]:
                    db.execute(
                        """INSERT INTO paper_strategy_bars
                        (id,user_id,paper_strategy_id,symbol,bar_date,bar_json)
                        VALUES(?,?,?,?,?,?)""",
                        (str(uuid.uuid4()), user["id"], strategy_id, symbol,
                         item["date"], json.dumps(item, sort_keys=True, allow_nan=False)),
                    )
            for mark in equity_marks:
                db.execute(
                    """INSERT INTO paper_strategy_equity_marks
                    (id,user_id,paper_strategy_id,account_id,mark_date,equity,cash,fees_paid,
                     benchmark_equity,turnover_notional,daily_return,benchmark_return)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user["id"], strategy_id, linked["account_id"],
                     mark["date"], str(mark["equity"]), str(mark["cash"]), str(mark["fees_paid"]),
                     str(mark["benchmark_equity"]), str(mark["turnover_notional"]),
                     str(mark["daily_return"]), str(mark["benchmark_return"])),
                )
            for fill in fills:
                db.execute(
                    """INSERT INTO paper_strategy_fills
                    (id,user_id,paper_strategy_id,account_id,symbol,side,quantity,fill_price,notional,fee,fill_type,filled_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user["id"], strategy_id, linked["account_id"],
                     fill["symbol"], fill["side"], str(fill["quantity"]), str(fill["fill_price"]),
                     str(fill["notional"]), str(fill["fee"]), fill["fill_type"],
                     datetime.fromisoformat(fill["date"].replace("Z", "+00:00")).isoformat()),
                )
            db.execute(
                "UPDATE paper_strategy_accounts SET state_json=?,updated_at=? WHERE paper_strategy_id=? AND user_id=?",
                (json.dumps(state, sort_keys=True), datetime.now(UTC).isoformat(), strategy_id, user["id"]),
            )
        return {
            "paper_strategy_id": strategy_id,
            "processed_bars": len(new_dates),
            "fills": fills,
            "equity_marks": equity_marks,
            "state": state,
            "execution_mode": "SIMULATED_ONLY",
            "broker_connected": False,
            "live_execution_authorized": False,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Paper strategy monitoring rejected: {type(exc).__name__}: {exc}") from exc


@router.get("/{strategy_id}/report")
def get_performance_report(
    strategy_id: str,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Return a persisted paper-performance report and compare it with frozen OOS evidence."""
    with connect() as db:
        row, manifest, _ = _manifest_for_strategy(db, strategy_id, user["id"])
        linked = db.execute(
            """SELECT psa.state_json,pa.starting_balance,pa.currency
            FROM paper_strategy_accounts psa JOIN paper_accounts pa ON pa.id=psa.account_id
            WHERE psa.paper_strategy_id=? AND psa.user_id=?""",
            (strategy_id, user["id"]),
        ).fetchone()
        if linked is None:
            raise HTTPException(409, "Attach this strategy to a paper account before requesting its report.")
        marks = db.execute(
            """SELECT mark_date,equity,cash,fees_paid,benchmark_equity,turnover_notional,
            daily_return,benchmark_return FROM paper_strategy_equity_marks
            WHERE paper_strategy_id=? AND user_id=? ORDER BY mark_date""",
            (strategy_id, user["id"]),
        ).fetchall()
        fill_count = db.execute(
            "SELECT COUNT(*) AS count FROM paper_strategy_fills WHERE paper_strategy_id=? AND user_id=?",
            (strategy_id, user["id"]),
        ).fetchone()["count"]
    if not marks:
        raise HTTPException(409, "No persisted paper marks yet. Submit new daily bars first.")
    starting_equity = float(linked["starting_balance"])
    ending_equity = float(marks[-1]["equity"])
    benchmark_equity = float(marks[-1]["benchmark_equity"])
    returns = [float(item["daily_return"]) for item in marks]
    mean_return = sum(returns) / len(returns)
    variance = sum((value - mean_return) ** 2 for value in returns) / max(1, len(returns) - 1)
    deviation = math.sqrt(variance)
    annualization = int(manifest["annualization_bars"])
    sharpe = mean_return / deviation * math.sqrt(annualization) if deviation > 1e-12 else 0.0
    peak = starting_equity
    max_drawdown = 0.0
    for item in marks:
        equity = float(item["equity"])
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)
    net_return = (ending_equity / starting_equity - 1.0) * 100.0
    benchmark_return = (benchmark_equity / starting_equity - 1.0) * 100.0
    turnover = sum(float(item["turnover_notional"]) for item in marks)
    fees_paid = float(json.loads(linked["state_json"]).get("fees_paid", 0.0))
    positive_days = sum(value > 0 for value in returns)
    validation = json.loads(row["validation_json"])
    backtest = {
        "net_return_pct": validation.get("net_return_pct"),
        "annualized_sharpe": validation.get("annualized_sharpe"),
        "max_drawdown_pct": validation.get("max_drawdown_pct"),
        "benchmark": validation.get("benchmark"),
    }
    alerts: list[str] = []
    if len(marks) < 20:
        alerts.append("INSUFFICIENT_SAMPLE: at least 20 persisted daily marks are recommended before judging live-paper drift.")
    if (datetime.now(UTC).date() - datetime.fromisoformat(marks[-1]["mark_date"].replace("Z", "+00:00")).date()).days > 7:
        alerts.append("STALE_DATA: the latest persisted paper mark is more than seven calendar days old.")
    backtest_dd = backtest.get("max_drawdown_pct")
    if backtest_dd is not None and max_drawdown * 100.0 > float(backtest_dd) + 5.0:
        alerts.append("DRAWDOWN_DRIFT: paper drawdown is more than five percentage points worse than frozen OOS validation.")
    backtest_return = backtest.get("net_return_pct")
    if len(marks) >= 20 and backtest_return is not None and net_return < float(backtest_return) - 5.0:
        alerts.append("RETURN_DRIFT: paper net return trails frozen OOS validation by more than five percentage points.")
    return {
        "paper_strategy_id": strategy_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "period": {"first_mark": marks[0]["mark_date"], "last_mark": marks[-1]["mark_date"], "daily_marks": len(marks)},
        "paper": {
            "starting_equity": round(starting_equity, 8),
            "ending_equity": round(ending_equity, 8),
            "net_return_pct": round(net_return, 8),
            "annualized_sharpe": round(sharpe, 8),
            "max_drawdown_pct": round(max_drawdown * 100.0, 8),
            "positive_day_rate_pct": round(positive_days / len(returns) * 100.0, 4),
            "turnover_notional": round(turnover, 8),
            "turnover_multiple": round(turnover / starting_equity, 8),
            "fees_paid": round(fees_paid, 8),
            "fill_count": int(fill_count),
            "currency": linked["currency"],
        },
        "benchmark": {
            "name": "equal-weight buy-and-hold frozen universe, gross of costs",
            "ending_equity": round(benchmark_equity, 8),
            "net_return_pct": round(benchmark_return, 8),
        },
        "frozen_backtest_oos": backtest,
        "drift_alerts": alerts,
        "data_quality_alerts": [
            alert for alert in alerts if alert.startswith("STALE_DATA") or alert.startswith("INSUFFICIENT_SAMPLE")
        ],
        "execution_mode": "SIMULATED_ONLY",
        "broker_connected": False,
        "live_execution_authorized": False,
    }


@router.get("/{strategy_id}/monitor")
def get_monitor_state(
    strategy_id: str,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    with connect() as db:
        row = db.execute(
            """SELECT psa.*, pa.name AS account_name, pa.currency
            FROM paper_strategy_accounts psa JOIN paper_accounts pa ON pa.id=psa.account_id
            WHERE psa.paper_strategy_id=? AND psa.user_id=?""",
            (strategy_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Paper strategy monitoring is not attached.")
        fills = db.execute(
            """SELECT symbol,side,quantity,fill_price,notional,fee,fill_type,filled_at
            FROM paper_strategy_fills WHERE paper_strategy_id=? AND user_id=?
            ORDER BY filled_at DESC LIMIT 200""",
            (strategy_id, user["id"]),
        ).fetchall()
    return {
        "paper_strategy_id": strategy_id,
        "account_name": row["account_name"],
        "currency": row["currency"],
        "state": json.loads(row["state_json"]),
        "fills": [dict(item) for item in fills],
        "execution_mode": "SIMULATED_ONLY",
        "broker_connected": False,
        "live_execution_authorized": False,
    }

