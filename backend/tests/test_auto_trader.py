from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace as NS

import pytest

from app.execution.auto_trader import AutoTrader, market_is_open_for_entries, reprice
from app.execution.journal import Journal
from app.execution.mt5_broker import MAGIC, MT5DemoBroker
from app.models.account import AccountSnapshot
from app.models.market import Quote
from app.models.oracle import OracleAnalysis
from app.models.risk import RiskValidation
from app.models.symbol import SymbolSpec
from app.models.trade import TradeCandidate

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)  # a Wednesday


def D(value):
    return Decimal(str(value))


def analysis(break_age=timedelta(minutes=6)):
    trade = TradeCandidate(
        "EURUSD", "BUY", "VALID", D("1.1000"), D("1.0980"), D("1.1050"),
        D("0.0020"), D("0.0050"), D("2.5"), D("1.0980"), (),
    )
    risk = RiskValidation(
        instrument="EURUSD", decision="TRADE", valid=True, reasons=(),
        checked_at=NOW, expires_at=NOW + timedelta(minutes=30),
    )
    return OracleAnalysis(
        "EURUSD", "TRADE", 1.0, 0.8,
        NS(sweep=NS(timestamp=NOW - timedelta(hours=1))),
        NS(structure_events=(NS(timestamp=NOW - break_age),)),
        trade, risk, ("ok",),
    )


class FakeBroker:
    def __init__(self, *, demo=True, status="FILLED", price="1.1001"):
        self.demo, self.status, self.price = demo, status, D(price)
        self.orders, self.exposure, self.loss = [], 0, D(0)
        self.naked, self.closed = [], []

    def get_account_snapshot(self):
        return AccountSnapshot(equity=D(10000), currency="USD", is_demo=self.demo, leverage=100)

    def get_symbol_spec(self, instrument):
        return SymbolSpec(instrument, D("0.00001"), D(1), D("0.01"), D(100), D("0.01"), D(100000))

    def get_quote(self, instrument):
        bid = self.price - D("0.0001")
        return Quote(instrument, NOW, bid, self.price, bid, "fake")

    def open_exposure(self):
        return self.exposure

    def realized_loss_today(self, now):
        return self.loss

    def closed_deals(self, now):
        return []

    def unprotected_positions(self):
        return self.naked

    def close_position(self, position):
        self.closed.append(position)
        return True

    def place_market_order(self, **order):
        self.orders.append(order)
        return NS(
            status=self.status, detail="d", ticket=1,
            protection_verified=True, position_ticket=1,
        )


def trader(tmp_path, broker, found=None, *, send=True):
    scanner = NS(scan=lambda checked_at: (None, (found or analysis(),)))
    return AutoTrader(
        broker=broker, scanner=scanner, journal=Journal(tmp_path / "j.jsonl"),
        stop_file=tmp_path / "STOP", send_orders=send, clock=lambda: NOW,
    )


def test_places_one_order_with_one_percent_risk_and_never_repeats(tmp_path):
    broker = FakeBroker()
    bot = trader(tmp_path, broker)
    bot.run_cycle()
    trader(tmp_path, broker).run_cycle()  # simulated restart
    assert len(broker.orders) == 1
    order = broker.orders[0]
    loss = (order["price"] - order["stop_loss"]) / D("0.00001") * order["volume"]
    assert D(0) < loss <= D(100)
    assert order["take_profit"] - order["price"] >= (order["price"] - order["stop_loss"]) * D("2.5")


def test_dry_run_sends_nothing(tmp_path):
    broker = FakeBroker()
    trader(tmp_path, broker, send=False).run_cycle()
    assert broker.orders == []


def test_news_warning_does_not_hide_technical_decision(tmp_path):
    broker = FakeBroker()
    found = replace(
        analysis(),
        decision="NO_TRADE",
        reasons=("no aligned 4H/1H structure", "NEWS_UNAVAILABLE: Provider HTTP 429"),
    )
    output = trader(tmp_path, broker, found, send=False).run_cycle()

    assert "EURUSD: NO_TRADE - no aligned 4H/1H structure" in output
    assert "SCAN WARNING: NEWS_UNAVAILABLE: Provider HTTP 429" in output
    assert not any("NO_TRADE - NEWS_UNAVAILABLE" in line for line in output)
    assert broker.orders == []


def test_refuses_real_account(tmp_path):
    broker = FakeBroker(demo=False)
    with pytest.raises(RuntimeError, match="not a demo"):
        trader(tmp_path, broker).run_cycle()
    assert broker.orders == []


@pytest.mark.parametrize("problem", ["stale", "drift", "open", "loss", "stopfile"])
def test_blocks_unsafe_orders(tmp_path, problem):
    broker = FakeBroker(price="1.1010" if problem == "drift" else "1.1001")
    broker.exposure = 1 if problem == "open" else 0
    broker.loss = D(400) if problem == "loss" else D(0)
    if problem == "stopfile":
        (tmp_path / "STOP").write_text("x")
    found = analysis(timedelta(hours=2)) if problem == "stale" else None
    trader(tmp_path, broker, found).run_cycle()
    assert broker.orders == []


def test_unknown_order_outcome_halts(tmp_path):
    broker = FakeBroker(status="UNKNOWN")
    trader(tmp_path, broker).run_cycle()
    assert (tmp_path / "STOP").exists()


def test_position_without_stop_is_closed_and_halts(tmp_path):
    broker = FakeBroker()
    broker.naked = [NS(ticket=7, magic=MAGIC)]
    trader(tmp_path, broker).run_cycle()
    assert broker.closed and (tmp_path / "STOP").exists() and broker.orders == []


def test_weekend_window():
    assert market_is_open_for_entries(NOW)
    assert not market_is_open_for_entries(datetime(2026, 12, 11, 20, tzinfo=UTC))
    assert not market_is_open_for_entries(datetime(2026, 12, 12, 10, tzinfo=UTC))


def test_reprice_rejects_price_beyond_drift_limit():
    assert isinstance(reprice(analysis(), D("1.0990"), D("0.00001")), str)


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    TRADE_ACTION_DEAL, ORDER_TYPE_BUY, ORDER_TYPE_SELL, ORDER_TIME_GTC = 1, 0, 1, 0

    def __init__(self, trade_mode=0, retcode=10009):
        self.trade_mode, self.retcode, self.sent = trade_mode, retcode, []

    def initialize(self):
        return True

    def account_info(self):
        return NS(equity=1000, currency="USD", trade_mode=self.trade_mode, leverage=100)

    def terminal_info(self):
        return NS(trade_allowed=True)

    def symbol_info(self, symbol):
        return NS(
            filling_mode=2, trade_tick_size=0.01, point=0.01, trade_stops_level=0,
            volume_min=0.01, volume_max=100.0, volume_step=0.01,
        )

    def order_check(self, request):
        return NS(retcode=0, comment="")

    def symbol_info_tick(self, symbol):
        return NS(bid=1.1, ask=1.1002)

    def order_send(self, request):
        self.sent.append(request)
        return NS(retcode=self.retcode, comment="c", order=5, deal=55, volume=0.05, price=1.101)

    def history_deals_get(self, **kwargs):
        if kwargs.get("ticket") != 55:
            return []
        return [NS(
            ticket=55, position_id=50, magic=MAGIC, symbol="EURUSDm",
            entry=0, type=0, volume=0.05,
        )]

    def positions_get(self, **kwargs):
        return [NS(
            ticket=500, identifier=50, magic=MAGIC, symbol=kwargs.get("symbol", "EURUSDm"),
            sl=1.09, tp=1.13, type=self.ORDER_TYPE_BUY, price_open=1.101, volume=0.05,
        )]


@pytest.mark.parametrize(
    ("trade_mode", "retcode", "status", "sends"),
    [(0, 10009, "FILLED", 1), (2, 10009, "REJECTED", 0), (1, 10009, "REJECTED", 0),
     (0, 10006, "REJECTED", 1), (0, 10010, "PARTIAL", 1), (0, 10012, "UNKNOWN", 1)],
)
def test_broker_only_sends_on_demo(trade_mode, retcode, status, sends):
    mt5 = FakeMT5(trade_mode, retcode)
    broker = MT5DemoBroker(mt5, symbols={"EURUSD": "EURUSDm"})
    broker.connect()
    result = broker.place_market_order(
        instrument="EURUSD", direction="BUY", volume=D("0.1"), price=D("1.1"),
        stop_loss=D("1.09"), take_profit=D("1.13"),
    )
    assert result.status == status and len(mt5.sent) == sends
    if status == "PARTIAL":
        assert result.filled_volume == D("0.05")
        assert result.fill_price == D("1.101")
    if sends:
        sent = mt5.sent[0]
        assert (sent["symbol"], sent["magic"], sent["type_filling"]) == ("EURUSDm", MAGIC, 1)
        assert sent["sl"] and sent["tp"]


@pytest.mark.parametrize("volume", [D("0"), D("0.105"), D("100.01")])
def test_broker_rejects_volume_outside_broker_constraints_before_sending(volume):
    mt5 = FakeMT5()
    broker = MT5DemoBroker(mt5, symbols={"EURUSD": "EURUSDm"})
    broker.connect()

    result = broker.place_market_order(
        instrument="EURUSD", direction="BUY", volume=volume, price=D("1.1"),
        stop_loss=D("1.09"), take_profit=D("1.13"),
    )

    assert result.status == "REJECTED"
    assert mt5.sent == []


def test_close_position_refuses_manual_or_unverified_positions():
    mt5 = FakeMT5()
    broker = MT5DemoBroker(mt5)
    broker.connect()
    manual = NS(ticket=500, magic=0, symbol="EURUSDm", type=mt5.ORDER_TYPE_BUY, volume=0.05)
    forged = NS(ticket=999, magic=MAGIC, symbol="EURUSDm", type=mt5.ORDER_TYPE_BUY, volume=0.05)

    assert broker.close_position(manual) is False
    assert broker.close_position(forged) is False
    assert mt5.sent == []


def test_flattens_bot_positions_before_weekend(tmp_path):
    from app.execution.auto_trader import weekend_flatten_time

    friday = datetime(2026, 12, 11, 21, tzinfo=UTC)
    assert weekend_flatten_time(friday) and not weekend_flatten_time(NOW)
    broker = FakeBroker()
    broker.bot_positions = lambda: [NS(ticket=3, symbol="EURUSD")]
    bot = trader(tmp_path, broker)
    bot.clock = lambda: friday
    bot.run_cycle()
    assert [p.ticket for p in broker.closed] == [3] and broker.orders == []



def test_emergency_stop_still_allows_weekend_risk_close(tmp_path):
    friday = datetime(2026, 12, 11, 21, tzinfo=UTC)
    broker = FakeBroker()
    position = NS(ticket=12, symbol="EURUSD", magic=MAGIC)
    broker.bot_positions = lambda: [position]
    (tmp_path / "STOP").write_text("operator emergency stop")
    bot = trader(tmp_path, broker)
    bot.clock = lambda: friday

    output = bot.run_cycle()

    assert broker.closed == [position]
    assert broker.orders == []
    assert output == ["weekend window: no new trades"]


def test_wrong_clock_offset_blocks_trading(tmp_path):
    broker = FakeBroker()
    broker.offset = timedelta(0)
    broker.measured_offset = lambda instrument: timedelta(hours=3)
    trader(tmp_path, broker).run_cycle()
    assert broker.orders == []


def test_unwritable_stop_file_still_halts(tmp_path):
    bot = trader(tmp_path, FakeBroker())
    bot.stop_file = tmp_path / "missing-dir" / "x" / "STOP"
    (tmp_path / "missing-dir").write_text("a file, so the folder cannot be created")
    bot.halt("test")
    assert bot._stopped()


def test_torn_journal_line_is_tolerated_only_at_the_end(tmp_path):
    journal = Journal(tmp_path / "j.jsonl")
    journal.append("A")
    with journal.path.open("a") as handle:
        handle.write('{"at": "x", "ev')
    assert [r["event"] for r in journal.records()] == ["A"]
    journal.append("B")
    with pytest.raises(json.JSONDecodeError):
        journal.records()  # the torn line is now in the middle: stop and look


def test_dry_run_record_does_not_block_a_real_order(tmp_path):
    broker = FakeBroker()
    trader(tmp_path, broker, send=False).run_cycle()
    trader(tmp_path, broker, send=True).run_cycle()
    assert len(broker.orders) == 1


def test_partial_fill_halts_and_does_not_claim_completion(tmp_path):
    broker = FakeBroker(status="PARTIAL")
    output = trader(tmp_path, broker).run_cycle()
    assert any("halted, reconcile MT5 (partial)" in line for line in output)
    assert (tmp_path / "STOP").exists()
    assert len(broker.orders) == 1


def test_unresolved_intent_after_restart_halts_all_new_entries(tmp_path):
    broker = FakeBroker()
    bot = trader(tmp_path, broker)
    bot.journal.append("INTENT", at=NOW, key="EURUSD:BUY:unresolved", order="BUY")
    output = bot.run_cycle()
    assert broker.orders == []
    assert (tmp_path / "STOP").exists()
    assert any("stopped:" in line for line in output)


@pytest.mark.parametrize(
    ("retcode", "closed"),
    [(10009, True), (10010, False), (10008, False), (10012, False)],
)
def test_safety_close_only_reports_a_completed_close(retcode, closed):
    mt5 = FakeMT5(retcode=retcode)
    broker = MT5DemoBroker(mt5)
    broker.connect()
    position = NS(ticket=500, magic=MAGIC, symbol="EURUSDm", type=mt5.ORDER_TYPE_BUY, volume=0.05)
    assert broker.close_position(position) is closed



def test_protection_close_exception_persistently_halts(tmp_path):
    broker = FakeBroker()
    broker.naked = [NS(ticket=7, magic=MAGIC)]
    broker.close_position = lambda position: (_ for _ in ()).throw(RuntimeError("MT5 timeout"))
    bot = trader(tmp_path, broker)

    output = bot.run_cycle()

    assert broker.orders == []
    assert bot.stop_file.exists()
    assert any(
        "close request failed: MT5 timeout" in item.get("reason", "")
        for item in bot.journal.records()
        if item["event"] == "HALT"
    )
    assert any("stopped:" in line for line in output)


def test_weekend_close_exception_persistently_halts(tmp_path):
    friday = datetime(2026, 12, 11, 21, tzinfo=UTC)
    broker = FakeBroker()
    broker.bot_positions = lambda: [NS(ticket=9, symbol="EURUSD")]
    broker.close_position = lambda position: (_ for _ in ()).throw(RuntimeError("MT5 timeout"))
    bot = trader(tmp_path, broker)
    bot.clock = lambda: friday

    output = bot.run_cycle()

    assert bot.stop_file.exists()
    assert any(
        "close request failed: MT5 timeout" in item.get("reason", "")
        for item in bot.journal.records()
    )
    assert output == ["weekend window: no new trades"]


def test_failed_weekend_close_halts_and_reports_manual_action(tmp_path):
    friday = datetime(2026, 12, 11, 21, tzinfo=UTC)
    broker = FakeBroker()
    broker.bot_positions = lambda: [NS(ticket=9, symbol="EURUSD")]
    broker.close_position = lambda position: False
    bot = trader(tmp_path, broker)
    bot.clock = lambda: friday
    output = bot.run_cycle()
    assert (tmp_path / "STOP").exists()
    assert any("weekend window" in line for line in output)
    assert "FAILED TO CLOSE EURUSD position 9" in bot.journal.records()[-1]["reason"]



@pytest.mark.parametrize(
    ("sl", "tp", "verified"),
    [(1.09, 1.13, True), (0.0, 1.13, False), (1.08, 1.13, False)],
)
def test_full_fill_requires_matching_broker_side_protection(sl, tp, verified):
    mt5 = FakeMT5()
    original = mt5.positions_get

    def positions_get(**kwargs):
        positions = original(**kwargs)
        positions[0].sl = sl
        positions[0].tp = tp
        return positions

    mt5.positions_get = positions_get
    broker = MT5DemoBroker(mt5, symbols={"EURUSD": "EURUSDm"})
    broker.connect()
    result = broker.place_market_order(
        instrument="EURUSD", direction="BUY", volume=D("0.1"), price=D("1.1"),
        stop_loss=D("1.09"), take_profit=D("1.13"),
    )
    if verified:
        assert result.status == "FILLED" and result.protection_verified
        assert result.position_ticket == 500
    else:
        assert result.status == "UNKNOWN" and not result.protection_verified


@pytest.mark.parametrize(
    ("direction", "price", "sl", "tp"),
    [
        ("BUY", D("1.1"), D("1.11"), D("1.13")),
        ("BUY", D("1.1"), D("1.09"), D("1.08")),
        ("SELL", D("1.1"), D("1.09"), D("1.08")),
        ("SELL", D("1.1"), D("1.12"), D("1.13")),
    ],
)
def test_broker_rejects_wrong_side_sl_tp_before_sending(direction, price, sl, tp):
    mt5 = FakeMT5()
    broker = MT5DemoBroker(mt5)
    broker.connect()
    result = broker.place_market_order(
        instrument="EURUSD", direction=direction, volume=D("0.1"), price=price,
        stop_loss=sl, take_profit=tp,
    )
    assert result.status == "REJECTED"
    assert mt5.sent == []


def test_full_history_is_used_for_position_closures():
    mt5 = FakeMT5()
    mt5.history_deals_get = lambda start, end: [
        NS(
            ticket=71, position_id=50, symbol="EURUSDm", magic=MAGIC,
            entry=0, type=0, time=1_797_000_000, volume=0.1, profit=0,
            commission=-0.2, swap=0, fee=0,
        ),
        NS(
            ticket=72, position_id=50, symbol="EURUSDm", magic=MAGIC,
            entry=1, type=1, time=1_797_000_001, volume=0.1, profit=12,
            commission=-1, swap=-0.5, fee=-0.1,
        ),
    ]
    mt5.positions_get = lambda **kwargs: []
    broker = MT5DemoBroker(mt5)
    broker.connect()
    now = datetime(2026, 12, 16, tzinfo=UTC)
    closed = broker.closed_deals(now)
    assert [(deal.ticket, deal.profit) for deal in closed] == [(72, D("10.4"))]
    lifecycle = broker.position_lifecycles(now)
    assert lifecycle[0].entry_deals == (71,)
    assert lifecycle[0].exit_deals == (72,)
    assert lifecycle[0].opened_volume == D("0.1")
    assert lifecycle[0].closed_volume == D("0.1")
    assert lifecycle[0].net_realized == D("10.2")


def test_lifecycle_mismatch_halts_new_entries(tmp_path):
    broker = FakeBroker()
    broker.bot_positions = lambda: [
        NS(identifier=999, ticket=999, symbol="EURUSD", volume=D("0.1"))
    ]
    broker.position_lifecycles = lambda now: []
    bot = trader(tmp_path, broker)
    output = bot.run_cycle()
    assert broker.orders == []
    assert (tmp_path / "STOP").exists()
    assert any(
        "missing entry history" in record.get("reason", "")
        for record in bot.journal.records()
    )
    assert any("stopped:" in line for line in output)


def test_lifecycle_reconciliation_records_net_pnl_and_deal_costs(tmp_path):
    broker = FakeBroker()
    broker.exposure = 1
    broker.bot_positions = lambda: []
    broker.closed_deals = lambda now: [
        NS(ticket=22, position_id=11, symbol="EURUSD", profit=D("8.7"))
    ]
    broker.position_lifecycles = lambda now: [
        NS(
            position_id=11, entry_deals=(21,), exit_deals=(22,),
            opened_volume=D("0.1"), closed_volume=D("0.1"),
            net_realized=D("8.7"), open_volume=D("0"),
        )
    ]
    bot = trader(tmp_path, broker)
    bot.run_cycle()
    records = bot.journal.records()
    assert any(r["event"] == "CLOSED" and r["deal"] == 22 for r in records)
    assert any(
        r["event"] == "LIFECYCLE_RECONCILED"
        and r["net_realized"] == "8.7"
        and r["closing_deals"] == 1
        for r in records
    )


def test_unavailable_position_protection_query_persistently_halts(tmp_path):
    broker = FakeBroker()

    def fail_positions():
        raise RuntimeError("MT5 positions unavailable")

    broker.unprotected_positions = fail_positions
    bot = trader(tmp_path, broker)
    bot.run_cycle()
    assert broker.orders == []
    assert (tmp_path / "STOP").exists()
    assert any(
        "cannot verify broker-side SL/TP" in record.get("reason", "")
        for record in bot.journal.records()
    )


def test_unavailable_deal_history_persistently_halts(tmp_path):
    broker = FakeBroker()
    broker.unprotected_positions = lambda: []

    def fail_history(now):
        raise RuntimeError("MT5 history unavailable")

    broker.closed_deals = fail_history
    bot = trader(tmp_path, broker)
    output = bot.run_cycle()
    assert broker.orders == []
    assert (tmp_path / "STOP").exists()
    assert any("stopped:" in line for line in output)
    assert any(
        "closing-deal history unavailable" in record.get("reason", "")
        for record in bot.journal.records()
    )


def test_mt5_lifecycle_reconciles_netting_reversal_volume():
    mt5 = FakeMT5()
    mt5.history_deals_get = lambda start, end: [
        NS(
            ticket=81, order=801, position_id=50, symbol="EURUSDm", magic=MAGIC,
            entry=0, type=0, time=100, time_msc=100000, volume=0.1,
            profit=0, commission=-0.1, swap=0, fee=0,
        ),
        NS(
            ticket=82, order=802, position_id=50, symbol="EURUSDm", magic=MAGIC,
            entry=2, type=1, time=101, time_msc=101000, volume=0.15,
            profit=2, commission=-0.2, swap=0, fee=-0.05,
        ),
    ]
    mt5.positions_get = lambda **kwargs: [
        NS(
            ticket=500, identifier=50, magic=MAGIC, symbol="EURUSDm",
            volume=0.05, type=mt5.ORDER_TYPE_SELL,
        )
    ]
    broker = MT5DemoBroker(mt5)
    broker.connect()

    lifecycle = broker.position_lifecycles(datetime(2026, 12, 16, tzinfo=UTC))[0]

    assert lifecycle.entry_deals == (81, 82)
    assert lifecycle.exit_deals == (82,)
    assert lifecycle.opened_volume == D("0.15")
    assert lifecycle.closed_volume == D("0.1")
    assert lifecycle.open_volume == D("0.05")
    assert lifecycle.net_realized == D("1.65")
    assert lifecycle.issues == ()


def test_mt5_bot_deals_preserve_all_fee_components():
    mt5 = FakeMT5()
    mt5.history_deals_get = lambda start, end: [
        NS(
            ticket=91, order=901, position_id=60, symbol="EURUSDm", magic=MAGIC,
            entry=0, type=0, time=100, volume=0.1, profit=0,
            commission=-0.2, swap=0, fee=-0.01,
        ),
        NS(
            ticket=92, order=902, position_id=60, symbol="EURUSDm", magic=0,
            entry=1, type=1, time=101, volume=0.1, profit=5,
            commission=-0.3, swap=-0.1, fee=-0.02,
        ),
    ]
    broker = MT5DemoBroker(mt5)
    broker.connect()

    deals = broker.bot_deals(datetime(2026, 12, 16, tzinfo=UTC))

    assert [deal.ticket for deal in deals] == [91, 92]
    assert deals[1].order_ticket == 902
    assert deals[1].commission == D("-0.3")
    assert deals[1].swap == D("-0.1")
    assert deals[1].fee == D("-0.02")
    assert deals[1].net == D("4.58")


def test_reconciler_journals_every_broker_deal_and_cost_component(tmp_path):
    broker = FakeBroker()
    broker.bot_positions = lambda: []
    broker.bot_deals = lambda now: [
        NS(
            ticket=101, order_ticket=1001, position_id=11, symbol="EURUSD",
            entry=0, deal_type=0, volume=D("0.1"), profit=D("0"),
            commission=D("-0.2"), swap=D("0"), fee=D("-0.01"), net=D("-0.21"),
        ),
        NS(
            ticket=102, order_ticket=1002, position_id=11, symbol="EURUSD",
            entry=1, deal_type=1, volume=D("0.1"), profit=D("5"),
            commission=D("-0.3"), swap=D("-0.1"), fee=D("-0.02"), net=D("4.58"),
        ),
    ]
    broker.position_lifecycles = lambda now: [
        NS(
            position_id=11, entry_deals=(101,), exit_deals=(102,),
            opened_volume=D("0.1"), closed_volume=D("0.1"),
            net_realized=D("4.37"), open_volume=D("0"), issues=(),
        )
    ]
    bot = trader(tmp_path, broker)

    bot._record_results()
    bot._reconcile_lifecycle()

    records = bot.journal.records()
    deal_records = [r for r in records if r["event"] == "BROKER_DEAL"]
    assert [r["deal"] for r in deal_records] == [101, 102]
    assert deal_records[0]["commission"] == "-0.2"
    assert deal_records[1]["fee"] == "-0.02"
    assert deal_records[1]["net"] == "4.58"
    assert any(r["event"] == "CLOSED" and r["deal"] == 102 for r in records)
    assert any(r["event"] == "LIFECYCLE_RECONCILED" for r in records)
    assert not bot.stop_file.exists()


def test_reprice_sell_converts_bid_chart_stop_to_ask_executable_levels():
    original = analysis()
    sell_trade = replace(
        original.trade,
        direction="SELL",
        stop_loss=D("1.1020"),
        take_profit=D("1.0950"),
        invalidation=D("1.1020"),
    )
    sell_analysis = replace(original, trade=sell_trade)

    result = reprice(
        sell_analysis,
        D("1.1000"),
        D("0.00001"),
        spread=D("0.00020"),
    )

    assert not isinstance(result, str)
    assert result.trade.stop_loss == D("1.10220")
    assert result.trade.take_profit == D("1.09450")
    assert result.trade.risk_distance == D("0.00220")
    assert result.trade.reward_distance / result.trade.risk_distance == D("2.5")


def test_auto_trader_sends_sell_with_ask_side_protection(tmp_path):
    broker = FakeBroker(price="1.1001")
    original = analysis()
    sell_trade = replace(
        original.trade,
        direction="SELL",
        stop_loss=D("1.1020"),
        take_profit=D("1.0950"),
        invalidation=D("1.1020"),
    )
    sell_analysis = replace(original, trade=sell_trade)

    trader(tmp_path, broker, sell_analysis).run_cycle()

    assert len(broker.orders) == 1
    order = broker.orders[0]
    assert order["direction"] == "SELL"
    assert order["price"] == D("1.1000")
    assert order["stop_loss"] == D("1.10210")
    assert order["take_profit"] == D("1.09475")
    assert (order["stop_loss"] - order["price"]) == (
        order["price"] - order["take_profit"]
    ) / D("2.5")


def test_sell_fill_requires_matching_ask_side_broker_protection():
    mt5 = FakeMT5()
    original = mt5.positions_get

    def positions_get(**kwargs):
        positions = original(**kwargs)
        positions[0].type = mt5.ORDER_TYPE_SELL
        positions[0].sl = 1.12
        positions[0].tp = 1.08
        positions[0].price_open = 1.1
        return positions

    mt5.positions_get = positions_get
    broker = MT5DemoBroker(mt5, symbols={"EURUSD": "EURUSDm"})
    broker.connect()

    result = broker.place_market_order(
        instrument="EURUSD",
        direction="SELL",
        volume=D("0.1"),
        price=D("1.1"),
        stop_loss=D("1.12"),
        take_profit=D("1.08"),
    )

    assert result.status == "FILLED"
    assert result.protection_verified
    assert result.position_ticket == 500
    assert mt5.sent[0]["type"] == mt5.ORDER_TYPE_SELL
    assert mt5.sent[0]["sl"] == 1.12
    assert mt5.sent[0]["tp"] == 1.08
