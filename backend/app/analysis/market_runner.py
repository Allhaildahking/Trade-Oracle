"""Provider-backed orchestration for the active six-pair market scan."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.analysis.report import render_market_report
from app.analysis.rotation import RotationDecision
from app.analysis.runner import OracleRunner
from app.analysis.scanner import DEFAULT_ACTIVE_INSTRUMENTS, active_universe
from app.data.http import ProviderError
from app.data.live_snapshot import LiveMarketSnapshotBuilder
from app.models.market_scan import MarketScan, PairAssessment
from app.models.oracle import OracleAnalysis


@dataclass(frozen=True, slots=True)
class MarketRunner:
    """Run the current active six-pair universe through the Oracle."""

    oracle: OracleRunner

    def scan(
        self,
        *,
        checked_at: datetime | None = None,
        rotation: RotationDecision | None = None,
    ) -> tuple[MarketScan, tuple[OracleAnalysis, ...]]:
        now = checked_at or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("checked_at must be timezone-aware")

        instruments = (
            active_universe(rotation)
            if rotation is not None
            else DEFAULT_ACTIVE_INSTRUMENTS
        )
        snapshot = None
        if all(hasattr(self.oracle, name) for name in ("market", "calendar", "news")):
            try:
                snapshot = LiveMarketSnapshotBuilder(
                    market=self.oracle.market,
                    calendar=self.oracle.calendar,
                    news=self.oracle.news,
                ).build(instruments, checked_at=now)
                if snapshot.news_error is not None:
                    # GDELT headlines currently contribute directional evidence only
                    # to XAU. FX scoring ignores headlines without a sentiment score,
                    # so keep FX analysis available while explicitly blocking gold.
                    reason = f"NEWS_UNAVAILABLE: {snapshot.news_error}"
                    analyses = tuple(
                        _blocked_analysis(instrument, reason)
                        if instrument.upper().startswith("XAUUSD")
                        else self.oracle.analyze_pair(
                            instrument,
                            checked_at=now,
                            snapshot=snapshot,
                        )
                        for instrument in instruments
                    )
                    return _build_scan(analyses, instruments), analyses
            except ProviderError as exc:
                # Calendar and other required provider failures remain hard blocks.
                analyses = tuple(
                    _blocked_analysis(
                        instrument,
                        f"DATA_ERROR: required live provider unavailable ({exc})",
                    )
                    for instrument in instruments
                )
                return _build_scan(analyses, instruments), analyses

        if snapshot is None:
            analyses = tuple(
                self.oracle.analyze_pair(instrument, checked_at=now)
                for instrument in instruments
            )
        else:
            analyses = tuple(
                self.oracle.analyze_pair(
                    instrument,
                    checked_at=now,
                    snapshot=snapshot,
                )
                for instrument in instruments
            )

        return _build_scan(analyses, instruments), analyses

    def run_report(
        self,
        *,
        checked_at: datetime | None = None,
        rotation: RotationDecision | None = None,
    ) -> tuple[str, tuple[OracleAnalysis, ...]]:
        """Run the market scan and render its report."""
        scan, analyses = self.scan(checked_at=checked_at, rotation=rotation)
        return render_market_report(scan), analyses


def _build_scan(
    analyses: tuple[OracleAnalysis, ...],
    instruments: tuple[str, ...],
) -> MarketScan:
    assessments = tuple(_assessment(analysis) for analysis in analyses)
    ranked = tuple(sorted(assessments, key=_ranking_key, reverse=True))
    return MarketScan(
        assessments=assessments,
        ranked=ranked,
        active_instruments=instruments,
    )


def _blocked_analysis(instrument: str, reason: str) -> OracleAnalysis:
    return OracleAnalysis(
        instrument=instrument,
        decision="BLOCKED",
        technical_score=0.0,
        weighted_score=0.0,
        setup=None,
        confirmation=None,
        trade=None,
        risk=None,
        reasons=(reason,),
    )


def _assessment(analysis: OracleAnalysis) -> PairAssessment:
    trade = analysis.trade
    return PairAssessment(
        instrument=analysis.instrument,
        decision=analysis.decision,
        weighted_score=analysis.weighted_score,
        risk_reward=(
            float(trade.risk_reward)
            if trade is not None and trade.risk_reward is not None
            else None
        ),
        direction=trade.direction if trade is not None else None,
        entry=trade.entry if trade is not None else None,
        stop_loss=trade.stop_loss if trade is not None else None,
        take_profit=trade.take_profit if trade is not None else None,
        invalidation=trade.invalidation if trade is not None else None,
        reasons=analysis.reasons,
    )


_DECISION_PRIORITY = {
    "TRADE": 5,
    "WATCH": 4,
    "WAIT": 3,
    "NO_TRADE": 2,
    "BLOCKED": 1,
}


def _ranking_key(candidate: PairAssessment) -> tuple[int, float, float, str]:
    return (
        _DECISION_PRIORITY[candidate.decision],
        candidate.weighted_score,
        candidate.risk_reward or 0.0,
        candidate.instrument,
    )
