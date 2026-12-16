"""One scan-and-trade cycle for a demo account."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

from app.analysis.market_runner import MarketRunner
from app.analysis.scanner import DEFAULT_ACTIVE_INSTRUMENTS
from app.analysis.trade import MIN_RISK_REWARD
from app.execution.execution_guard import ExecutionPolicy, approve_execution
from app.execution.journal import Journal
from app.execution.mt5_broker import MAGIC
from app.models.oracle import OracleAnalysis

MAX_BREAK_AGE = timedelta(minutes=10)
MAX_SWEEP_AGE = timedelta(hours=12)
MAX_ENTRY_DRIFT = Decimal("0.20")  # fraction of the planned stop distance
MAX_TRADES_PER_DAY = 3


def demo_policy() -> ExecutionPolicy:
    """About 1% risk per trade; daily stop at 3% (6% for accounts under 30 USD)."""
    return ExecutionPolicy(
        enabled=True,
        require_demo_account=True,
        max_risk_per_trade_cash=Decimal("0.01"),
        cash_risk_balance_threshold=Decimal("0.01"),
        risk_above_cash_threshold_percent=Decimal("0.95"),  # a little under 1%: slippage, fees
        max_daily_loss_percent=Decimal("6"),
        max_open_positions=1,
        allowed_instruments=DEFAULT_ACTIVE_INSTRUMENTS,
    )


def market_is_open_for_entries(now: datetime) -> bool:
    """No new trades near or during the weekend close (UTC)."""
    now = now.astimezone(UTC)
    day, hour = now.weekday(), now.hour
    if day == 4 and hour >= 17:
        return False
    if day == 5 or (day == 6 and hour < 22):
        return False
    return True


def weekend_flatten_time(now: datetime) -> bool:
    """Close bot trades before the weekend gap can jump past a stop loss."""
    now = now.astimezone(UTC)
    day, hour = now.weekday(), now.hour
    return (day == 4 and hour >= 20) or day == 5 or (day == 6 and hour < 22)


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


def reprice(
    analysis: OracleAnalysis,
    price: Decimal,
    tick: Decimal,
    *,
    spread: Decimal = Decimal("0"),
) -> OracleAnalysis | str:
    """Rebuild protection at the executable quote, retaining at least 1:2.5 R:R.

    Strategy levels are Bid-chart prices. BUY exits execute on Bid, so their
    stop remains unchanged. SELL exits execute on Ask, so the chart stop is
    shifted by the live spread before sizing and broker submission.
    """
    trade = analysis.trade
    if spread < 0:
        return "live spread is invalid"
    if abs(price - trade.entry) > trade.risk_distance * MAX_ENTRY_DRIFT:
        return "price has moved too far from the planned entry"
    buy = trade.direction == "BUY"
    chart_stop = trade.stop_loss
    executable_stop = chart_stop if buy else chart_stop + spread
    stop = _to_tick(
        executable_stop, tick, ROUND_FLOOR if buy else ROUND_CEILING
    )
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
    _halted: bool = field(default=False, init=False)
    _clock_alerted: bool = field(default=False, init=False)

    def halt(self, reason: str) -> None:
        """Stop all new orders until a person deletes the stop file."""
        self._halted = True  # holds even if the stop file cannot be written
        try:
            self.stop_file.parent.mkdir(parents=True, exist_ok=True)
            self.stop_file.write_text(reason + "\n", encoding="utf-8")
            self.journal.append("HALT", reason=reason)
        except OSError as exc:
            self._tell(f"Could not write the stop file: {exc}")
        self._tell(f"Trade Oracle HALTED: {reason}")

    def _stopped(self) -> bool:
        return self._halted or self.stop_file.exists()

    def _unresolved_intents(self) -> list[str]:
        """Return order intents with no definitive broker outcome in the journal."""
        records = self.journal.records()
        intents = {
            record.get("key")
            for record in records
            if record.get("event") == "INTENT" and record.get("key")
        }
        resolved = {
            record.get("key")
            for record in records
            if record.get("event") in ("FILLED", "REJECTED") and record.get("key")
        }
        return sorted(intents - resolved)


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
        self._reconcile_lifecycle()
        unresolved = self._unresolved_intents()
        if unresolved:
            self.halt(
                "unresolved order intent(s) require broker-history reconciliation: "
                + ", ".join(unresolved)
            )
        if weekend_flatten_time(self.clock()):
            for position in self.broker.bot_positions():
                try:
                    closed = self.broker.close_position(position)
                except Exception as exc:
                    closed = False
                    failure = f"close request failed: {exc}; "
                else:
                    failure = ""
                if closed:
                    self._tell(f"Closed {position.symbol} before the weekend")
                else:
                    self.halt(
                        f"FAILED TO CLOSE {position.symbol} position {position.ticket}: "
                        f"{failure}before the weekend; check MT5 immediately"
                    )
        if not market_is_open_for_entries(self.clock()):
            return ["weekend window: no new trades"]
        if self._stopped():
            return [f"stopped: delete {self.stop_file} to resume"]
        clock_problem = self._clock_problem()
        if clock_problem:
            return [clock_problem]

        _, analyses = self.scanner.scan(checked_at=self.clock())
        log = []
        news_warnings = sorted({
            reason
            for analysis in analyses
            for reason in analysis.reasons
            if reason.startswith("NEWS_UNAVAILABLE:")
        })
        for analysis in analyses:
            technical_reasons = tuple(
                reason
                for reason in analysis.reasons
                if not reason.startswith("NEWS_UNAVAILABLE:")
            )
            detail = "; ".join(technical_reasons)
            log.append(
                f"{analysis.instrument}: {analysis.decision}"
                + (f" - {detail}" if detail else "")
            )
        log.extend(f"SCAN WARNING: {warning}" for warning in news_warnings)
        candidates = sorted(
            (a for a in analyses if a.decision == "TRADE"),
            key=lambda a: a.weighted_score,
            reverse=True,
        )
        for analysis in candidates:
            log.append(f"{analysis.instrument}: {self._execute(analysis)}")
            if self._stopped():
                break
        return log

    def _clock_problem(self) -> str | None:
        measure = getattr(self.broker, "measured_offset", None)
        if measure is None:
            return None
        measured = measure(DEFAULT_ACTIVE_INSTRUMENTS[0])
        if measured is not None and measured != self.broker.offset:
            hours = measured.total_seconds() / 3600
            message = (
                f"MT5 clock offset looks wrong: set MT5_SERVER_UTC_OFFSET_HOURS={hours:g}. "
                "No trading until fixed."
            )
            if not self._clock_alerted:
                self._clock_alerted = True
                self._tell(message)
            return message
        return None

    def _execute(self, analysis: OracleAnalysis) -> str:
        now = self.clock()
        reason = stale_signal_reason(analysis, now)
        if reason:
            return f"skipped, {reason}"

        records = self.journal.records()
        key = signal_key(analysis)
        handled = ("INTENT",) if self.send_orders else ("INTENT", "DRY_RUN")
        if any(r.get("key") == key for r in records if r["event"] in handled):
            return "skipped, already handled"
        today = now.date().isoformat()
        if sum(r["event"] == "INTENT" and r["at"].startswith(today) for r in records) >= (
            MAX_TRADES_PER_DAY
        ):
            return "skipped, daily trade limit reached"

        instrument = analysis.instrument
        spec = self.broker.get_symbol_spec(instrument)
        quote = self.broker.get_quote(instrument)
        if quote.bid is None or quote.ask is None or quote.bid <= 0 or quote.ask < quote.bid:
            return "skipped, live bid/ask quote is invalid"
        price = quote.ask if analysis.trade.direction == "BUY" else quote.bid
        spread = quote.ask - quote.bid
        repriced = reprice(
            analysis, price, spec.trade_tick_size, spread=spread
        )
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
        if self._stopped():
            return "skipped, stop file present"

        # Written before sending: a crash must never lead to a second order.
        self.journal.append(
            "INTENT",
            at=now,
            key=key,
            order=summary,
            instrument=instrument,
            direction=trade.direction,
            volume=str(approval.volume),
            entry=str(trade.entry),
            stop_loss=str(trade.stop_loss),
            take_profit=str(trade.take_profit),
        )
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
        self.journal.append(
            result.status,
            key=key,
            detail=result.detail,
            ticket=result.ticket,
            position_ticket=getattr(result, "position_ticket", None),
            protection_verified=getattr(result, "protection_verified", False),
        )
        if result.status == "FILLED" and not getattr(result, "protection_verified", False):
            self.halt(
                f"broker fill for {summary} lacks independently verified broker-side SL/TP; "
                "inspect MT5 immediately"
            )
            return "halted, broker-side protection not verified"
        if result.status in ("UNKNOWN", "PARTIAL"):
            self.halt(
                f"order requires broker reconciliation for {summary}: "
                f"{result.status} {result.detail}"
            )
            return f"halted, reconcile MT5 ({result.status.lower()})"
        self._tell(
            f"{result.status}: {summary} "
            f"(filled={getattr(result, 'filled_volume', None)}, "
            f"price={getattr(result, 'fill_price', None)}; {result.detail})"
        )
        self._protect_positions()
        return f"{result.status.lower()}, {summary}"

    def _protect_positions(self) -> None:
        try:
            positions = self.broker.unprotected_positions()
        except Exception as exc:
            self.halt(f"cannot verify broker-side SL/TP for open positions: {exc}")
            return
        for position in positions:
            if getattr(position, "magic", None) != MAGIC:
                self.halt(
                    f"refusing to manage position {getattr(position, 'ticket', 'unknown')}: "
                    "it is not positively identified as a Trade Oracle position"
                )
                continue
            try:
                closed = self.broker.close_position(position)
            except Exception as exc:
                closed = False
                failure = f"close request failed: {exc}; "
            else:
                failure = ""
            self.halt(
                f"Trade Oracle position {position.ticket} had no stop loss or target; "
                + failure
                + ("it was closed" if closed else "CLOSE IT BY HAND NOW")
            )

    def _reconcile_lifecycle(self) -> None:
        """Fail closed when MT5 history, live positions, and journal deals disagree."""
        rebuild = getattr(self.broker, "position_lifecycles", None)
        positions_getter = getattr(self.broker, "bot_positions", None)
        if rebuild is None or positions_getter is None:
            return  # lightweight test doubles and non-MT5 adapters may not expose history
        try:
            lifecycles = rebuild(self.clock())
            positions = positions_getter()
            records = self.journal.records()
            deals_getter = getattr(self.broker, "bot_deals", None)
            broker_deals = deals_getter(self.clock()) if callable(deals_getter) else None
        except Exception as exc:
            self.halt(f"MT5 lifecycle reconciliation unavailable: {exc}")
            return

        problems: list[str] = []
        lifecycle_ids = {item.position_id for item in lifecycles}
        live_ids = {
            int(position.identifier)
            for position in positions
            if getattr(position, "identifier", None) is not None
        }
        if live_ids - lifecycle_ids:
            problems.append(
                "live bot position(s) missing entry history: "
                + ", ".join(map(str, sorted(live_ids - lifecycle_ids)))
            )

        journalled_exits = {
            int(record["deal"])
            for record in records
            if record.get("deal") is not None
            and (
                record.get("event") == "CLOSED"
                or (
                    record.get("event") == "BROKER_DEAL"
                    and record.get("entry") in (1, 2, 3)
                )
            )
        }
        history_exits: set[int] = set()
        total_realized = Decimal("0")
        for item in lifecycles:
            history_exits.update(item.exit_deals)
            total_realized += item.net_realized
            problems.extend(
                f"position {item.position_id}: {issue}"
                for issue in getattr(item, "issues", ())
            )
            if item.closed_volume > item.opened_volume:
                problems.append(f"position {item.position_id} closed more volume than was opened")
            remaining = item.opened_volume - item.closed_volume
            if remaining < 0:
                remaining = Decimal("0")
            tolerance = Decimal("0.00000001")
            if abs(remaining - item.open_volume) > tolerance:
                problems.append(
                    f"position {item.position_id} volume mismatch: "
                    f"opened={item.opened_volume}, closed={item.closed_volume}, "
                    f"broker_open={item.open_volume}"
                )
        missing_journal = history_exits - journalled_exits
        if missing_journal:
            problems.append(
                "closing deal(s) missing from journal: "
                + ", ".join(map(str, sorted(missing_journal)))
            )
        journal_not_in_history = journalled_exits - history_exits
        if journal_not_in_history:
            problems.append(
                "journal closing deal(s) absent from MT5 history: "
                + ", ".join(map(str, sorted(journal_not_in_history)))
            )

        if broker_deals is not None:
            journalled_deals = {
                int(record["deal"]): record
                for record in records
                if record.get("event") == "BROKER_DEAL" and record.get("deal") is not None
            }
            history_by_ticket = {deal.ticket: deal for deal in broker_deals}
            missing_records = set(history_by_ticket) - set(journalled_deals)
            extra_records = set(journalled_deals) - set(history_by_ticket)
            if missing_records:
                problems.append(
                    "broker deal(s) missing from journal: "
                    + ", ".join(map(str, sorted(missing_records)))
                )
            if extra_records:
                problems.append(
                    "journal deal(s) absent from broker history: "
                    + ", ".join(map(str, sorted(extra_records)))
                )
            fields = (
                ("position_id", "position", False),
                ("order_ticket", "order", False),
                ("symbol", "symbol", False),
                ("entry", "entry", False),
                ("deal_type", "type", False),
                ("volume", "volume", True),
                ("profit", "profit", True),
                ("commission", "commission", True),
                ("swap", "swap", True),
                ("fee", "fee", True),
                ("net", "net", True),
            )
            for ticket in sorted(set(history_by_ticket) & set(journalled_deals)):
                broker_deal = history_by_ticket[ticket]
                journal_record = journalled_deals[ticket]
                for attribute, field_name, is_decimal in fields:
                    expected = getattr(broker_deal, attribute)
                    actual = journal_record.get(field_name)
                    if is_decimal:
                        matches = abs(Decimal(str(actual)) - Decimal(str(expected))) <= Decimal(
                            "0.00000001"
                        )
                    else:
                        matches = actual == expected
                    if not matches:
                        problems.append(
                            f"deal {ticket} {field_name} mismatch: "
                            f"journal={actual}, broker={expected}"
                        )

        if problems:
            self.halt("position lifecycle mismatch: " + "; ".join(problems))
            return
        totals = {
            field: sum(
                (getattr(deal, field) for deal in broker_deals), Decimal("0")
            )
            for field in ("profit", "commission", "swap", "fee", "net")
        } if broker_deals is not None else {}
        self.journal.append(
            "LIFECYCLE_RECONCILED",
            open_positions=len(positions),
            tracked_positions=len(lifecycles),
            closing_deals=len(history_exits),
            net_realized=str(total_realized),
            **{f"broker_{key}": str(value) for key, value in totals.items()},
        )

    def _record_results(self) -> None:
        deals_getter = getattr(self.broker, "bot_deals", None)
        if callable(deals_getter):
            try:
                deals = deals_getter(self.clock())
            except Exception as exc:
                self.halt(
                    "MT5 deal history unavailable; lifecycle cannot be reconciled: "
                    f"{exc}",
                )
                return
            records = self.journal.records()
            known_deals = {
                int(record["deal"])
                for record in records
                if record.get("event") == "BROKER_DEAL" and record.get("deal") is not None
            }
            known_closes = {
                int(record["deal"])
                for record in records
                if record.get("event") == "CLOSED" and record.get("deal") is not None
            }
            for deal in deals:
                if deal.ticket not in known_deals:
                    self.journal.append(
                        "BROKER_DEAL",
                        deal=deal.ticket,
                        position=deal.position_id,
                        order=deal.order_ticket,
                        symbol=deal.symbol,
                        entry=deal.entry,
                        type=deal.deal_type,
                        volume=str(deal.volume),
                        profit=str(deal.profit),
                        commission=str(deal.commission),
                        swap=str(deal.swap),
                        fee=str(deal.fee),
                        net=str(deal.net),
                    )
                if deal.entry in (1, 2, 3) and deal.ticket not in known_closes:
                    self.journal.append(
                        "CLOSED",
                        deal=deal.ticket,
                        position=deal.position_id,
                        symbol=deal.symbol,
                        profit=str(deal.net),
                    )
                    self._tell(f"CLOSED {deal.symbol}: {deal.net}")
            return

        known = {r.get("deal") for r in self.journal.records() if r["event"] == "CLOSED"}
        try:
            deals = self.broker.closed_deals(self.clock())
        except Exception as exc:
            self.halt(
                "MT5 closing-deal history unavailable; lifecycle cannot be reconciled: "
                f"{exc}",
            )
            return
        for deal in deals:
            if deal.ticket not in known:
                self.journal.append(
                    "CLOSED",
                    deal=deal.ticket,
                    position=deal.position_id,
                    symbol=deal.symbol,
                    profit=str(deal.profit),
                )
                self._tell(f"CLOSED {deal.symbol}: {deal.profit}")
