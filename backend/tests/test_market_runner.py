from datetime import UTC, datetime
from types import SimpleNamespace

# Ruff currently reports I001 for this valid first-party import block.
# Keep the test imports explicit while the upstream import-sort behavior is resolved.
# ruff: noqa: I001

import pytest

from app.analysis.market_runner import MarketRunner
from app.analysis.rotation import RotationDecision
from app.data.http import ProviderError
from app.models.oracle import OracleAnalysis


ACTIVE = ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "XAUUSD", "USDCAD")
CHECKED_AT = datetime(2026, 9, 25, 8, tzinfo=UTC)


def make_analysis(instrument: str, score: float) -> OracleAnalysis:
    return OracleAnalysis(
        instrument=instrument,
        decision="NO_TRADE",
        technical_score=score,
        weighted_score=score,
        setup=None,
        confirmation=None,
        trade=None,
        risk=None,
        reasons=("technical scan completed",),
    )


class FakeOracle:
    def __init__(self) -> None:
        self.instruments: list[str] = []

    def analyze_pair(
        self,
        instrument: str,
        *,
        checked_at: datetime,
        snapshot=None,
    ) -> OracleAnalysis:
        self.instruments.append(instrument)
        return make_analysis(instrument, 0.5)


def test_market_runner_executes_active_six_pair_universe() -> None:
    oracle = FakeOracle()
    runner = MarketRunner(oracle=oracle)

    result, analyses = runner.scan(checked_at=CHECKED_AT)

    assert result.active_instruments == ACTIVE
    assert oracle.instruments == list(ACTIVE)
    assert tuple(item.instrument for item in analyses) == ACTIVE
    assert len(result.ranked) == 6


def test_market_runner_uses_rotated_sixth_pair() -> None:
    oracle = FakeOracle()
    runner = MarketRunner(oracle=oracle)
    rotation = RotationDecision(
        active_instrument="AUDUSD",
        evaluations=(),
        changed=True,
        reason="test rotation",
    )

    result, analyses = runner.scan(checked_at=CHECKED_AT, rotation=rotation)

    expected = ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "XAUUSD", "AUDUSD")
    assert result.active_instruments == expected
    assert oracle.instruments == list(expected)
    assert tuple(item.instrument for item in analyses) == expected


def test_market_runner_rejects_naive_timestamp() -> None:
    runner = MarketRunner(oracle=FakeOracle())

    with pytest.raises(ValueError, match="timezone-aware"):
        runner.scan(checked_at=datetime(2026, 9, 25, 8))


def test_market_runner_renders_report_from_same_scan() -> None:
    oracle = FakeOracle()
    runner = MarketRunner(oracle=oracle)

    report, analyses = runner.run_report(checked_at=CHECKED_AT)

    assert "TRADE ORACLE MARKET REPORT" in report
    assert "Active universe: EURUSD, GBPUSD, USDJPY, USDCHF, XAUUSD, USDCAD" in report
    assert "1. XAUUSD | NO_TRADE | score=0.500 | direction=N/A | RR=N/A" in report
    assert "6. EURUSD | NO_TRADE | score=0.500 | direction=N/A | RR=N/A" in report
    assert tuple(item.instrument for item in analyses) == ACTIVE


def test_market_runner_blocks_gold_but_keeps_fx_scan_when_news_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.analysis.market_runner as market_runner_module

    oracle = FakeOracle()
    oracle.market = object()
    oracle.calendar = object()
    oracle.news = object()

    class FailedNewsSnapshot:
        def __init__(self, **kwargs) -> None:
            pass

        def build(self, instruments, *, checked_at):
            return SimpleNamespace(news_error="GDELT timeout")

    monkeypatch.setattr(
        market_runner_module, "LiveMarketSnapshotBuilder", FailedNewsSnapshot
    )
    result, analyses = MarketRunner(oracle=oracle).scan(checked_at=CHECKED_AT)

    assert result.active_instruments == ACTIVE
    by_instrument = {item.instrument: item for item in analyses}
    assert by_instrument["XAUUSD"].decision == "BLOCKED"
    assert "NEWS_UNAVAILABLE" in by_instrument["XAUUSD"].reasons[0]
    assert all(
        by_instrument[instrument].decision == "NO_TRADE"
        for instrument in ACTIVE
        if instrument != "XAUUSD"
    )
    assert oracle.instruments == [item for item in ACTIVE if item != "XAUUSD"]


def test_market_runner_still_blocks_when_required_provider_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.analysis.market_runner as market_runner_module

    oracle = FakeOracle()
    oracle.market = object()
    oracle.calendar = object()
    oracle.news = object()

    class FailedRequiredSnapshot:
        def __init__(self, **kwargs) -> None:
            pass

        def build(self, instruments, *, checked_at):
            raise ProviderError("calendar unavailable")

    monkeypatch.setattr(
        market_runner_module, "LiveMarketSnapshotBuilder", FailedRequiredSnapshot
    )
    result, analyses = MarketRunner(oracle=oracle).scan(checked_at=CHECKED_AT)

    assert result.active_instruments == ACTIVE
    assert all(item.decision == "BLOCKED" for item in analyses)
    assert all("required live provider unavailable" in item.reasons[0] for item in analyses)
    assert oracle.instruments == []
