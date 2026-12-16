from decimal import Decimal
import json
from types import SimpleNamespace as NS

import pytest

from scripts.audit_mt5_lifecycle import (
    expected_protection_by_order,
    protection_issues,
    read_journal,
)


class FakeMT5:
    ORDER_TYPE_BUY = 0


def test_protection_audit_accepts_tick_aligned_buy_position():
    position = NS(
        symbol="XAUUSDmicro",
        ticket=10,
        type=FakeMT5.ORDER_TYPE_BUY,
        sl=3700.0,
        tp=3750.0,
        price_open=3720.0,
    )
    info = NS(trade_tick_size=0.01)

    assert protection_issues(position, info, FakeMT5()) == []


def test_protection_audit_detects_missing_and_misaligned_levels():
    position = NS(
        symbol="XAUUSDmicro",
        ticket=11,
        type=FakeMT5.ORDER_TYPE_BUY,
        sl=0.0,
        tp=3750.005,
        price_open=3720.0,
    )
    info = NS(trade_tick_size=0.01)

    issues = protection_issues(position, info, FakeMT5())

    assert any("missing broker-side SL or TP" in issue for issue in issues)
    assert any("TP is not tick-aligned" in issue for issue in issues)


def test_journal_reader_does_not_create_missing_directory(tmp_path):
    path = tmp_path / "not-created" / "journal.jsonl"

    assert read_journal(path) == []
    assert not path.parent.exists()


def test_journal_reader_tolerates_only_a_torn_final_line(tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_text(
        json.dumps({"event": "INTENT"}) + "\n" + '{"event":',
        encoding="utf-8",
    )

    assert read_journal(path) == [{"event": "INTENT"}]

    path.write_text(
        '{"event":' + "\n" + json.dumps({"event": "FILLED"}),
        encoding="utf-8",
    )
    with pytest.raises(json.JSONDecodeError):
        read_journal(path)


def test_expected_protection_uses_filled_order_to_find_original_intent():
    records = [
        {
            "event": "INTENT",
            "key": "XAUUSDmicro:BUY:one",
            "stop_loss": "3700.00",
            "take_profit": "3750.00",
        },
        {
            "event": "FILLED",
            "key": "XAUUSDmicro:BUY:one",
            "ticket": 123,
            "protection_verified": True,
        },
    ]

    expected = expected_protection_by_order(records)

    assert expected[123]["stop_loss"] == "3700.00"
    assert expected[123]["take_profit"] == "3750.00"
    assert Decimal(expected[123]["stop_loss"]) < Decimal(expected[123]["take_profit"])
