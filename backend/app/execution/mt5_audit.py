"""Pure helpers for read-only MT5 lifecycle diagnostics."""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from typing import Any


def aligned(value: Decimal, tick_size: Decimal) -> bool:
    return tick_size > 0 and value > 0 and value / tick_size == (
        value / tick_size
    ).to_integral_value()


def protection_issues(position: Any, info: Any, mt5: Any) -> list[str]:
    symbol = str(position.symbol)
    tick_size = Decimal(str(getattr(info, "trade_tick_size", 0) or 0))
    stop_loss = Decimal(str(getattr(position, "sl", 0) or 0))
    take_profit = Decimal(str(getattr(position, "tp", 0) or 0))
    open_price = Decimal(str(getattr(position, "price_open", 0) or 0))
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
