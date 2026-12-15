"""Deterministic 15M setup candidate detection."""

from __future__ import annotations

from decimal import Decimal

from app.analysis.break_retest import detect_break_retests
from app.analysis.displacement import detect_displacements
from app.analysis.liquidity_sweep import detect_liquidity_sweeps
from app.analysis.regime import detect_regime
from app.analysis.structure import detect_structure
from app.models.fundamental import PairBias
from app.models.liquidity import LiquidityLevel
from app.models.market import Candle
from app.models.setup import SetupCandidate
from app.models.structure import StructureSnapshot


def _higher_timeframe_direction(
    snapshots: tuple[StructureSnapshot, ...],
) -> str | None:
    """Require fresh, aligned BOS events; a CHoCH leaves direction unconfirmed.

    A change of character is an early reversal warning, not confirmation that
    the new trend is established. Wait for a subsequent BOS in that direction.
    """
    if len(snapshots) != 2:
        return None

    latest = [
        max(snapshot.events, key=lambda event: event.timestamp)
        if snapshot.events
        else None
        for snapshot in snapshots
    ]
    if any(event is None or event.kind != "BOS" for event in latest):
        return None

    directions = {event.direction for event in latest if event is not None}
    return next(iter(directions)) if len(directions) == 1 else None


def detect_setup_candidate(
    candles_15m: list[Candle],
    *,
    pair_bias: PairBias,
    htf_structure: tuple[StructureSnapshot, ...] = (),
    liquidity_levels: tuple[LiquidityLevel, ...] = (),
) -> SetupCandidate:
    """Build a setup from technical structure; fundamentals remain contextual.

    Direction is derived from aligned 4H and 1H structure, never from news or
    fundamental scoring. A setup still needs 15M liquidity, displacement and
    break/retest evidence before it can become a candidate.
    """
    if not candles_15m:
        raise ValueError("candles_15m must not be empty")

    instrument = candles_15m[0].instrument
    if pair_bias.instrument != instrument:
        raise ValueError("pair_bias instrument must match candles_15m")

    regime = detect_regime(candles_15m)
    structure_15m = detect_structure(candles_15m)
    sweeps = detect_liquidity_sweeps(candles_15m, liquidity_levels)
    displacements = detect_displacements(candles_15m)

    # Confirmed swing highs/lows are the support/resistance map. Use the latest
    # levels only so old, irrelevant pivots do not dominate retest detection.
    structure_levels = tuple(
        dict.fromkeys(swing.price for swing in structure_15m.swings[-20:])
    )
    break_retests = detect_break_retests(
        candles_15m,
        levels=structure_levels,
        tolerance=Decimal("0"),
    )

    reasons: list[str] = []
    technical_direction = _higher_timeframe_direction(htf_structure)
    desired_direction = technical_direction

    if technical_direction is None:
        reasons.append(
            "4H and 1H structure are not aligned: latest BOS events are missing "
            "or CHoCH is transitional"
        )
    else:
        reasons.append(f"4H and 1H BOS structure aligned: {technical_direction}")

    if pair_bias.direction == "NEUTRAL":
        reasons.append("fundamental context is neutral; technical direction remains primary")
    elif technical_direction is not None and (
        ("BULLISH" if pair_bias.direction == "BUY" else "BEARISH")
        != technical_direction
    ):
        reasons.append("fundamental context conflicts with technical direction; not a veto")
    else:
        reasons.append(f"fundamental context: {pair_bias.direction}")

    if regime.regime == "UNSTABLE":
        reasons.append("market regime is unstable")
    else:
        reasons.append(f"15M regime: {regime.regime}")

    matching_sweep = next(
        (item for item in reversed(sweeps) if item.direction == desired_direction),
        None,
    )
    matching_displacement = next(
        (item for item in reversed(displacements) if item.direction == desired_direction),
        None,
    )
    matching_break_retest = next(
        (item for item in reversed(break_retests) if item.direction == desired_direction),
        None,
    )

    if matching_sweep:
        reasons.append("15M liquidity sweep confirmed")
    if matching_displacement:
        reasons.append("15M displacement confirmed")
    if matching_break_retest:
        reasons.append("15M swing-level break and retest confirmed")

    technical_complete = all(
        (desired_direction, matching_sweep, matching_displacement, matching_break_retest)
    )
    accepted = (
        technical_complete
        and regime.regime not in {"UNSTABLE", "HIGH_VOLATILITY"}
    )

    direction = (
        "BUY" if technical_direction == "BULLISH"
        else "SELL" if technical_direction == "BEARISH"
        else "NEUTRAL"
    )
    if accepted:
        reasons.append("higher-timeframe structure and 15M price action align")
        status = "CANDIDATE"
    else:
        reasons.append("technical setup evidence is incomplete or conflicting")
        status = "REJECTED"

    return SetupCandidate(
        instrument=instrument,
        timeframe="15M",
        direction=direction,
        status=status,
        fundamental_score=pair_bias.score,
        regime=regime,
        structure_events=structure_15m.events,
        sweep=matching_sweep,
        displacement=matching_displacement,
        break_retest=matching_break_retest,
        reasons=tuple(reasons),
    )
