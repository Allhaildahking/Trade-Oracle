"""One scan-and-trade cycle for a demo account."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

from app.analysis.market_runner import MarketRunner
from app.analysis.scanner import DEFAULT_ACTIVE_INSTRUMENTS
from app.analysis.trade import MIN_RISK_REWARD
from app.execution.execution_guard import ExecutionPolicy, approve_execution
from app.execution.journal import Journal
from app.models.oracle import OracleAnalysis

MAX_BREAK_AGE = timedelta(minutes=10)
MAX_SWEEP_AGE = timedelta(hours=12)
MAX_ENTRY_DRIFT = Decimal("0.20")  # fraction of the planned stop distance
MAX_TRADES_PER_DAY = 3


def demo_policy() -> ExecutionPolicy:
    """1% risk per trade; daily stop at 3% (6% for accounts under 30 USD)."""
    return ExecutionPolicy(
        enabled=True,
        require_demo_account=True,
        max_risk_per_trade_cash=Decimal("0.01"),
        cash_risk_balance_threshold=Decimal("0.01"),
        risk_above_cash_threshold_percent=Decimal("1"),
        max_daily_loss_percent=Decimal("6"),
        max_open_positions=1,
        allowed_instruments=DEFAULT_ACTIVE_INSTRUMENTS,
    )


def market_is_open_for_entries(now: datetime) -> bool:
    """No new trades near or during the weekend close (UTC)."""
    now = now.astimezone(UTC)
    day, hour = now.weekday(), now.hour
    if day == 4 and hour >= 19:
        return False
    if day == 5 or (day == 6 and hour < 22):
        return False
    return True


def signal_key(analysis: OracleAnalysis) -> str:
    event = analysis.confirmation.structure_events[-1]
    return f"{analysis.instrument}:{analysis.trade.direction}:{event.timestamp.isoformat()}"


def stale_signal_reason(analysis: OracleAnalysis, now: datetime) -> str | None:
    """The analyser scans old history, so only recent evidence may be traded."""
    if analysis.confirmation is None or not analysis.confirmation.structure_events:
        return "no 5M structure break"
    if analysis.setup is None or analysis.setup.sweep is None:
        return "no 15M liquidity sweep"
    broke = analysis.confirmation.structure_events[-1].timestamp
    if now - (broke + timedelta(minutes=5)) > MAX_BREAK_AGE:
        return "5M break is too old"
    if now - analysis.setup.sweep.timestamp > MAX_SWEEP_AGE:
        return "15M sweep is too old"
    return None


def reprice(analysis: OracleAnalysis, price: Decimal, tick: Decimal) -> OracleAnalysis | str:
    """Rebuild the trade at the current price, keeping the stop and 1:2.5 target."""
    trade = analysis.trade
    if abs(price - trade.entry) > trade.risk_distance * MAX_ENTRY_DRIFT:
        return "price has moved too far from the planned entry"
    buy = trade.direction == "BUY"
    stop = _to_tick(trade.stop_loss, tick, ROUND_FLOOR if buy else ROUND_CEILING)
    risk = price - stop if buy else stop - price
    if risk <= 0:
        return "price is already beyond the stop loss"
    target = price + risk * MIN_RISK_REWARD if buy else price - risk * MIN_RISK_REWARD
    target = _to_tick(target, tick, ROUND_CEILING if buy else ROUND_FLOOR)
    reward = abs(target - price)
    return replace(
        analysis,
        trade=replace(
            trade,
            entry=price,
            stop_loss=stop,
            take_profit=target,
            risk_distance=risk,
            reward_distance=reward,
            risk_reward=reward / risk,
            invalidation=stop,
        ),
    )


def _to_tick(value: Decimal, tick: Decimal, rounding: str) -> Decimal:
    return (value / tick).to_integral_value(rounding=rounding) * tick


@dataclass
class AutoTrader:
    broker: Any
    scanner: MarketRunner
    journal: Journal
    stop_file: Path
    send_orders: bool = False
    notify: Callable[[str], None] = lambda message: None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def halt(self, reason: str) -> None:
        """Stop all new orders until a person deletes the stop file."""
        self.stop_file.parent.mkdir(parents=True, exist_ok=True)
        self.stop_file.write_text(reason + "\n", encoding="utf-8")
        self.journal.append("HALT", reason=reason)
        self._tell(f"Trade Oracle HALTED: {reason}")

    def _tell(self, message: str) -> None:
        try:
            self.notify(message)
        except Exception as exc:  # a failed alert must not interrupt trade safety
            self.journal.append("NOTIFY_FAILED", error=str(exc))

    def run_cycle(self) -> list[str]:
        """Return a short human-readable log of what happened."""
        if not self.broker.get_account_snapshot().is_demo:
            raise RuntimeError("Refusing to run: the connected account is not a demo account")
        self._protect_positions()
        self._record_results()
        if self.stop_file.exists():
            return [f"stopped: delete {self.stop_file} to resume"]
        if not market_is_open_for_entries(self.clock()):
            return ["weekend window: no new trades"]

        _, analyses = self.scanner.scan(checked_at=self.clock())
        log = [
            f"{a.instrument}: {a.decision} - {a.reasons[-1] if a.reasons else ''}"
            for a in analyses
        ]
        candidates = sorted(
            (a for a in analyses if a.decision == "TRADE"),
            key=lambda a: a.weighted_score,
            reverse=True,
        )
        for analysis in candidates:
            log.append(f"{analysis.instrument}: {self._execute(analysis)}")
            if self.stop_file.exists():
                break
        return log

    def _execute(self, analysis: OracleAnalysis) -> str:
        now = self.clock()
        reason = stale_signal_reason(analysis, now)
        if reason:
            return f"skipped, {reason}"

        records = self.journal.records()
        key = signal_key(analysis)
        if any(r.get("key") == key for r in records if r["event"] in ("INTENT", "DRY_RUN")):
            return "skipped, already handled"
        today = now.date().isoformat()
        if sum(r["event"] == "INTENT" and r["at"].startswith(today) for r in records) >= (
            MAX_TRADES_PER_DAY
        ):
            return "skipped, daily trade limit reached"

        instrument = analysis.instrument
        spec = self.broker.get_symbol_spec(instrument)
        quote = self.broker.get_quote(instrument)
        price = quote.ask if analysis.trade.direction == "BUY" else quote.bid
        repriced = reprice(analysis, price, spec.trade_tick_size)
        if isinstance(repriced, str):
            return f"skipped, {repriced}"

        now = self.clock()
        approval = approve_execution(
            analysis=repriced,
            account=self.broker.get_account_snapshot(),
            quote=quote,
            symbol_spec=spec,
            now=now,
            open_positions=self.broker.open_exposure(),
            daily_realized_loss=self.broker.realized_loss_today(now),
            policy=demo_policy(),
        )
        if not approval.approved:
            return f"rejected, {approval.reasons[-1]}"

        trade = repriced.trade
        summary = (
            f"{trade.direction} {approval.volume} {instrument} @ {trade.entry} "
            f"SL {trade.stop_loss} TP {trade.take_profit}"
        )
        if not self.send_orders:
            self.journal.append("DRY_RUN", at=now, key=key, order=summary)
            self._tell(f"DRY RUN (no order sent): {summary}")
            return f"dry run, would {summary}"
        if self.stop_file.exists():
            return "skipped, stop file present"

        # Written before sending: a crash must never lead to a second order.
        self.journal.append("INTENT", at=now, key=key, order=summary)
        try:
            result = self.broker.place_market_order(
                instrument=instrument,
                direction=trade.direction,
                volume=approval.volume,
                price=trade.entry,
                stop_loss=trade.stop_loss,
                take_profit=trade.take_profit,
            )
        except Exception as exc:
            self.halt(f"order outcome unknown for {summary}: {exc}")
            return "halted, check MT5"
        self.journal.append(result.status, key=key, detail=result.detail, ticket=result.ticket)
        if result.status == "UNKNOWN":
            self.halt(f"order outcome unknown for {summary}: {result.detail}")
            return "halted, check MT5"
        self._tell(f"{result.status}: {summary} ({result.detail})")
        self._protect_positions()
        return f"{result.status.lower()}, {summary}"

    def _protect_positions(self) -> None:
        for position in self.broker.unprotected_positions():
            closed = self.broker.close_position(position)
            self.halt(
                f"position {position.ticket} had no stop loss or target; "
                + ("it was closed" if closed else "CLOSE IT BY HAND NOW")
            )

    def _record_results(self) -> None:
        known = {r.get("deal") for r in self.journal.records() if r["event"] == "CLOSED"}
        for deal in self.broker.closed_deals(self.clock()):
            if deal.ticket not in known:
                self.journal.append(
                    "CLOSED",
                    deal=deal.ticket,
                    position=deal.position_id,
                    symbol=deal.symbol,
                    profit=str(deal.profit),
                )
                self._tell(f"CLOSED {deal.symbol}: {deal.profit}")
