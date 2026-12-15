from datetime import UTC, datetime
from decimal import Decimal

# Ruff reports I001 for this otherwise valid first-party import block.
# ruff: noqa: I001

from app.data.http import ProviderError
from app.data.live_snapshot import LiveMarketSnapshotBuilder
from app.models.market import Quote


CHECKED_AT = datetime(2026, 12, 15, 18, tzinfo=UTC)


class FakeMarket:
    def get_candles(self, instrument, timeframe, *, start=None, end=None, limit=500):
        return []

    def get_quote(self, instrument):
        return Quote(
            instrument=instrument,
            timestamp=CHECKED_AT,
            bid=Decimal("1"),
            ask=Decimal("1.01"),
            mid=Decimal("1.005"),
            source="test",
        )


class FakeCalendar:
    def get_events(self, *, countries, start=None, end=None):
        return []


class FailedNews:
    def get_news(self, **kwargs):
        raise ProviderError("test outage")


class EmptyNews:
    def get_news(self, **kwargs):
        return []


def test_gold_micro_symbol_resolves_to_gold_and_usd() -> None:
    from app.data.live_snapshot import _instrument_currencies

    assert _instrument_currencies("XAUUSDmicro") == ("XAU", "USD")


def test_news_outage_is_distinct_from_a_valid_empty_feed() -> None:
    failed = LiveMarketSnapshotBuilder(
        market=FakeMarket(), calendar=FakeCalendar(), news=FailedNews()
    ).build(("XAUUSDmicro",), checked_at=CHECKED_AT)
    empty = LiveMarketSnapshotBuilder(
        market=FakeMarket(), calendar=FakeCalendar(), news=EmptyNews()
    ).build(("XAUUSDmicro",), checked_at=CHECKED_AT)

    assert failed.news_error == "test outage"
    assert failed.markets["XAUUSDmicro"].news == ()
    assert empty.news_error is None
    assert empty.markets["XAUUSDmicro"].news == ()
