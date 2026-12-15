from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace as NS

import pytest

from app.analysis.risk import validate_trade
from app.data import ff_export
from app.data.finance_calendar import FinanceCalendarProvider
from app.data.http import ProviderError
from app.models.fundamental import EconomicEvent
from app.models.market import Quote

NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)


def check(events):
    return validate_trade(
        trade=NS(instrument="EURUSD", status="VALID", risk_reward=Decimal(3),
                 risk_distance=Decimal("0.002")),
        confirmation=NS(status="CONFIRMED"),
        setup_regime="TRENDING",
        fundamental_aligned=True,
        checked_at=NOW,
        quote=Quote("EURUSD", NOW, Decimal("1.1000"), Decimal("1.1001"), Decimal("1.1"), "t"),
        economic_events=events,
    ).decision


def event(importance):
    return EconomicEvent("x", "united states", "USD", "CPI", NOW + timedelta(minutes=10),
                         importance)


def test_red_and_high_events_block():
    assert check((event("red"),)) == "BLOCKED"
    assert check((event("High"),)) == "BLOCKED"


def test_quiet_window_is_allowed_but_missing_calendar_is_not():
    assert check(()) == "TRADE"
    assert check(None) == "BLOCKED"


def test_stale_feed_is_refused(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps([{"currency": "USD", "datetime_utc": NOW.isoformat(),
                                 "scraped_at": "2020-01-01T00:00:00Z"}]))
    provider = FinanceCalendarProvider(path, max_age=timedelta(hours=12))
    with pytest.raises(ProviderError, match="stale"):
        provider.get_events(countries=("united states",), start=NOW, end=NOW)


def test_export_rows_are_converted(monkeypatch):
    row = {"title": "CPI", "country": "USD", "date": "2026-12-09T08:30:00-05:00",
           "impact": "High", "forecast": "0.3%", "previous": ""}
    monkeypatch.setattr(ff_export, "get_json", lambda *a, **k: [row])
    converted = ff_export.fetch_rows()[0]
    assert converted["impact"] == "red"
    assert converted["datetime_utc"] == "2026-12-09T13:30:00+00:00"
    monkeypatch.setattr(ff_export, "get_json", lambda *a, **k: [{**row, "impact": "??"}])
    with pytest.raises(ProviderError):
        ff_export.fetch_rows()


def test_event_two_hours_ahead_blocks_new_trade():
    soon = EconomicEvent("x", "united states", "USD", "NFP", NOW + timedelta(hours=2), "red")
    later = EconomicEvent("x", "united states", "USD", "NFP", NOW + timedelta(hours=6), "red")
    assert check((soon,)) == "BLOCKED"
    assert check((later,)) == "TRADE"


def test_feed_not_covering_today_is_refused(tmp_path):
    old = (datetime.now(UTC) - timedelta(days=9)).isoformat()
    path = tmp_path / "c.json"
    path.write_text(json.dumps([{"currency": "USD", "datetime_utc": old,
                                 "scraped_at": datetime.now(UTC).isoformat()}]))
    with pytest.raises(ProviderError, match="cover"):
        FinanceCalendarProvider(path, max_age=timedelta(hours=3)).get_events(
            countries=("united states",), start=NOW, end=NOW)
