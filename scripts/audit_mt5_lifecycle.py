"""Read-only audit of Trade Oracle positions, broker protection, deals, and journal.

This script never submits, modifies, or closes orders and never writes to the journal.
Run it with a logged-in MT5 demo terminal:
    python scripts/audit_mt5_lifecycle.py
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from typing import Any

from app.execution.mt5_broker import MAGIC, MT5DemoBroker

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "trade-oracle-data"
HISTORY_START = datetime(2000, 1, 1, tzinfo=UTC)
ENTRY_IN = 0
ENTRY_OUT = 1
ENTRY_INOUT = 2
ENTRY_OUT_BY = 3
CLOSING_ENTRIES = {ENTRY_OUT, ENTRY_INOUT, ENTRY_OUT_BY}
EPSILON = Decimal("0.00000001")


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.strip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\\\"'"))


def symbol_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in os.getenv("MT5_SYMBOL_MAP", "").split(","):
        internal, separator, broker_symbol = item.partition("=")
        if separator and internal.strip() and broker_symbol.strip():
            mapping[internal.strip()] = broker_symbol.strip()
    return mapping


def decimal_field(item: Any, name: str) -> Decimal:
    return Decimal(str(getattr(item, name, 0) or 0))


def deal_net(deal: Any) -> Decimal:
    return sum(
        (decimal_field(deal, name) for name in ("profit", "commission", "swap", "fee")),
        Decimal("0"),
    )


def aligned(value: Decimal, tick_size: Decimal) -> bool:
    return tick_size > 0 and value > 0 and value / tick_size == (
        value / tick_size
    ).to_integral_value()


def protection_issues(position: Any, info: Any, mt5: Any) -> list[str]:
    symbol = str(position.symbol)
    tick_size = decimal_field(info, "trade_tick_size")
    stop_loss = decimal_field(position, "sl")
    take_profit = decimal_field(position, "tp")
    open_price = decimal_field(position, "price_open")
    issues: list[str] = []
    if tick_size <= 0:
        return [f"{symbol} {position.ticket}: broker tick size unavailable"]
    if stop_loss <= 0 or take_profit <= 0:
        issues.append(f"{symbol} {position.ticket}: missing broker-side SL or TP")
    if stop_loss > 0 and not aligned(stop_loss, tick_size):
        issues.append(f"{symbol} {position.ticket}: SL is not tick-aligned")
    if take_profit > 0 and not aligned(take_profit, tick_size):
        issues.append(f"{symbol} {position.ticket}: TP is not tick-aligned")
    is_buy = position.type == mt5.ORDER_TYPE_BUY
    if open_price <= 0:
        issues.append(f"{symbol} {position.ticket}: broker entry price unavailable")
    elif stop_loss > 0 and take_profit > 0 and is_buy and not (
        stop_loss < open_price < take_profit
    ):
        issues.append(f"{symbol} {position.ticket}: BUY SL/TP is on the wrong side of entry")
    elif stop_loss > 0 and take_profit > 0 and not is_buy and not (
        take_profit < open_price < stop_loss
    ):
        issues.append(f"{symbol} {position.ticket}: SELL SL/TP is on the wrong side of entry")
    return issues


def read_journal(path: Path) -> list[dict]:
    """Read journal records without creating directories or modifying the file."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    records: list[dict] = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            if index != len(lines) - 1:
                raise
    return records


def expected_protection_by_order(records: list[dict]) -> dict[int, dict]:
    intents = {
        record.get("key"): record
        for record in records
        if record.get("event") == "INTENT" and record.get("key")
    }
    expected: dict[int, dict] = {}
    for record in records:
        if record.get("event") != "FILLED" or not record.get("ticket"):
            continue
        intent = intents.get(record.get("key"))
        if intent and all(intent.get(key) is not None for key in ("stop_loss", "take_profit")):
            expected[int(record["ticket"])] = intent
    return expected


def audit(broker: MT5DemoBroker, journal_path: Path) -> int:
    account = broker.get_account_snapshot()
    if not account.is_demo:
        print("STOP: connected account is not a demo account.")
        return 2

    now = datetime.now(UTC)
    positions = broker.bot_positions()
    deals = broker._deals(HISTORY_START, now)
    records = read_journal(journal_path)
    expected_by_order = expected_protection_by_order(records)

    bot_entries = [
        deal for deal in deals
        if getattr(deal, "magic", None) == MAGIC
        and getattr(deal, "entry", None) == ENTRY_IN
        and int(getattr(deal, "position_id", 0) or 0) > 0
    ]
    position_ids = {int(deal.position_id) for deal in bot_entries}
    bot_deals = [
        deal for deal in deals
        if int(getattr(deal, "position_id", 0) or 0) in position_ids
    ]
    duplicate_tickets = sorted(
        ticket for ticket in {int(deal.ticket) for deal in bot_deals}
        if sum(int(item.ticket) == ticket for item in bot_deals) > 1
    )

    print("TRADE ORACLE MT5 LIFECYCLE AUDIT (READ ONLY)")
    print(f"Account mode: DEMO | Equity: {account.equity} {account.currency}")
    print(f"History query: {HISTORY_START.isoformat()} to {now.isoformat()}")
    print(f"Returned account deals: {len(deals)}")
    print(f"Trade Oracle entry deals: {len(bot_entries)}")
    print(f"Trade Oracle live positions: {len(positions)}")
    print("History completeness depends on the broker-retained history available to MT5.")
    print("For a lifetime audit, set the MT5 Account History tab to All History.")

    errors: list[str] = []
    warnings: list[str] = []
    if duplicate_tickets:
        errors.append(f"duplicate broker deal tickets: {duplicate_tickets}")
    if not deals:
        warnings.append("MT5 returned no history deals; lifetime history cannot be established.")
    if not bot_entries and not positions:
        warnings.append(
            "No Trade Oracle entry deals or live positions were found in returned history."
        )

    lifecycles = broker.position_lifecycles(now)
    lifecycle_by_id = {item.position_id: item for item in lifecycles}
    live_by_id = {
        int(position.identifier): position
        for position in positions
        if getattr(position, "identifier", None) is not None
    }

    print("\nBROKER POSITIONS")
    if not positions:
        print("No open Trade Oracle positions.")
    for position in positions:
        info = broker.mt5.symbol_info(position.symbol)
        if info is None:
            errors.append(f"{position.symbol} {position.ticket}: symbol metadata unavailable")
            continue
        issues = protection_issues(position, info, broker.mt5)
        errors.extend(issues)
        print(
            f"- {position.symbol} ticket={position.ticket} identifier={position.identifier} "
            f"type={'BUY' if position.type == broker.mt5.ORDER_TYPE_BUY else 'SELL'} "
            f"volume={position.volume} entry={position.price_open} "
            f"SL={position.sl} TP={position.tp}"
        )

        entry_deals = [
            deal for deal in bot_entries
            if int(deal.position_id) == int(position.identifier)
        ]
        linked_intents = [
            expected_by_order[int(getattr(deal, "order", 0) or 0)]
            for deal in entry_deals
            if int(getattr(deal, "order", 0) or 0) in expected_by_order
        ]
        if linked_intents:
            intent = linked_intents[-1]
            tick = Decimal(str(info.trade_tick_size))
            expected_sl = Decimal(str(intent["stop_loss"]))
            expected_tp = Decimal(str(intent["take_profit"]))
            if (
                abs(decimal_field(position, "sl") - expected_sl) > tick / 2
                or abs(decimal_field(position, "tp") - expected_tp) > tick / 2
            ):
                errors.append(
                    f"{position.symbol} {position.ticket}: broker SL/TP differs from "
                    f"journal intent {expected_sl}/{expected_tp}"
                )
            else:
                print("  Journal intent comparison: MATCH")
        elif entry_deals:
            warnings.append(
                f"{position.symbol} {position.ticket}: original intended SL/TP not available "
                "in journal; geometry and broker-side presence were checked only."
            )

    print("\nPOSITION LIFECYCLES")
    if not lifecycles:
        print("No lifecycles reconstructed from returned history.")
    for lifecycle in lifecycles:
        grouped = [
            deal for deal in bot_deals
            if int(getattr(deal, "position_id", 0) or 0) == lifecycle.position_id
        ]
        gross_profit = sum((decimal_field(deal, "profit") for deal in grouped), Decimal("0"))
        commissions = sum((decimal_field(deal, "commission") for deal in grouped), Decimal("0"))
        swaps = sum((decimal_field(deal, "swap") for deal in grouped), Decimal("0"))
        fees = sum((decimal_field(deal, "fee") for deal in grouped), Decimal("0"))
        net = gross_profit + commissions + swaps + fees
        print(
            f"- position_id={lifecycle.position_id} symbol={lifecycle.symbol} "
            f"entry_deals={lifecycle.entry_deals} exit_deals={lifecycle.exit_deals}"
        )
        print(
            f"  opened={lifecycle.opened_volume} closed={lifecycle.closed_volume} "
            f"live={lifecycle.open_volume} | profit={gross_profit} commission={commissions} "
            f"swap={swaps} fee={fees} net={net}"
        )
        if lifecycle.closed_volume > lifecycle.opened_volume + EPSILON:
            errors.append(f"position {lifecycle.position_id}: closed volume exceeds opened volume")
        expected_open = max(Decimal("0"), lifecycle.opened_volume - lifecycle.closed_volume)
        if abs(expected_open - lifecycle.open_volume) > EPSILON:
            errors.append(
                f"position {lifecycle.position_id}: volume mismatch "
                f"(opened={lifecycle.opened_volume}, closed={lifecycle.closed_volume}, "
                f"live={lifecycle.open_volume})"
            )
        if any(getattr(deal, "entry", None) == ENTRY_INOUT for deal in grouped):
            errors.append(
                f"position {lifecycle.position_id}: reversal (INOUT) deal found; "
                "current lifecycle volume model cannot safely reconcile reversals"
            )

        for deal in sorted(grouped, key=lambda item: (getattr(item, "time_msc", 0), item.ticket)):
            print(
                f"  deal={deal.ticket} order={getattr(deal, 'order', 0)} "
                f"entry={deal.entry} volume={deal.volume} profit={deal.profit} "
                f"commission={getattr(deal, 'commission', 0)} swap={getattr(deal, 'swap', 0)} "
                f"fee={getattr(deal, 'fee', 0)} net={deal_net(deal)}"
            )

    live_without_history = set(live_by_id) - set(lifecycle_by_id)
    if live_without_history:
        errors.append(f"live position(s) missing entry history: {sorted(live_without_history)}")

    journalled_exits = {
        int(record["deal"]): record
        for record in records
        if record.get("event") == "CLOSED" and record.get("deal") is not None
    }
    broker_exits = {
        int(deal.ticket): deal
        for deal in bot_deals
        if getattr(deal, "entry", None) in CLOSING_ENTRIES
    }
    missing_journal = sorted(set(broker_exits) - set(journalled_exits))
    missing_broker = sorted(set(journalled_exits) - set(broker_exits))
    if missing_journal:
        warnings.append(f"broker closing deals not yet recorded in journal: {missing_journal}")
    if missing_broker:
        errors.append(f"journal closing deals absent from returned MT5 history: {missing_broker}")
    for ticket in sorted(set(broker_exits) & set(journalled_exits)):
        journal_net = Decimal(str(journalled_exits[ticket].get("profit", "0")))
        broker_net = deal_net(broker_exits[ticket])
        if abs(journal_net - broker_net) > EPSILON:
            errors.append(
                f"deal {ticket}: journal net {journal_net} differs from broker net {broker_net}"
            )

    print("\nAUDIT FINDINGS")
    for item in errors:
        print(f"FAIL: {item}")
    for item in warnings:
        print(f"WARN: {item}")
    if errors:
        print(f"AUDIT RESULT: FAIL ({len(errors)} errors, {len(warnings)} warnings)")
        return 2
    if warnings:
        print(f"AUDIT RESULT: INCOMPLETE ({len(warnings)} warnings)")
        return 1
    print("AUDIT RESULT: PASS. Broker protection, lifecycle volumes, and journal parity match.")
    return 0


def main() -> int:
    load_env_file(ROOT / ".env")
    broker = MT5DemoBroker(
        symbols=symbol_map(),
        server_utc_offset=timedelta(
            hours=float(os.getenv("MT5_SERVER_UTC_OFFSET_HOURS") or 0)
        ),
    )
    try:
        broker.connect(os.getenv("MT5_TERMINAL_PATH") or None)
        return audit(broker, DATA / "journal.jsonl")
    except Exception as exc:
        print(f"AUDIT ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        broker.close()


if __name__ == "__main__":
    raise SystemExit(main())
