"""Deterministic 5M confirmation for 15M setup candidates."""

from __future__ import annotations

from decimal import Decimal
from statistics import median

from app.analysis.displacement import detect_displacements
from app.analysis.liquidity_sweep import detect_liquidity_sweeps
from app.analysis.structure import detect_structure
from app.models.confirmation import Confirmation5M
from app.models.liquidity import LiquidityLevel
from app.models.market import Candle
from app.models.setup import SetupCandidate


def _relative_volume_ratio(
    candles: list[Candle],
    displacement_timestamp,
    *,
    lookback: int = 20,
) -> Decimal | None:
    """Return displacement-bar tick volume / prior median, if data is usable."""
    ordered = sorted(
        (candle for candle in candles if candle.is_complete),
        key=lambda candle: candle.timestamp,
    )
    target_index = next(
        (i for i, candle in enumerate(ordered) if candle.timestamp == displacement_timestamp),
        None,
    )
    if target_index is None:
        return None
    target_volume = ordered[target_index].volume
    if target_volume is None or target_volume <= 0:
        return None
    baseline = [
        candle.volume
        for candle in ordered[max(0, target_index - lookback):target_index]
        if candle.volume is not None and candle.volume > 0
    ]
    if len(baseline) < min(10, lookback):
        return None
    typical = median(baseline)
    if typical <= 0:
        return None
    return target_volume / typical


def confirm_5m(
    candles_5m: list[Candle],
    *,
    setup: SetupCandidate,
    liquidity_levels: tuple[LiquidityLevel, ...] = (),
) -> Confirmation5M:
    """Confirm a 15M setup with 5M structure, displacement and participation.

    Relative tick volume is applied only when the broker supplies enough valid
    volume history. Missing volume is explicitly neutral, never fabricated.
    """
    if not candles_5m:
        raise ValueError("candles_5m must not be empty")

    instrument = candles_5m[0].instrument
    if setup.instrument != instrument:
        raise ValueError("setup instrument must match candles_5m")
    if setup.status != "CANDIDATE":
        raise ValueError("setup must be a CANDIDATE")

    desired = "BULLISH" if setup.direction == "BUY" else "BEARISH"
    structure = detect_structure(candles_5m)
    displacements = detect_displacements(candles_5m)
    sweeps = detect_liquidity_sweeps(candles_5m, liquidity_levels)

    aligned_events = tuple(
        event for event in structure.events if event.direction == desired
    )
    displacement = next(
        (item for item in reversed(displacements) if item.direction == desired),
        None,
    )
    sweep = next(
        (item for item in reversed(sweeps) if item.direction == desired),
        None,
    )

    reasons: list[str] = [
        f"15M setup direction: {setup.direction}",
        f"5M structure: {len(aligned_events)} aligned event(s)",
    ]
    if displacement:
        reasons.append("5M displacement confirmed")
    if sweep:
        reasons.append("5M liquidity sweep supports the setup")
    else:
        reasons.append("no aligned 5M liquidity sweep")

    volume_ratio = (
        _relative_volume_ratio(candles_5m, displacement.timestamp)
        if displacement is not None
        else None
    )
    volume_ok = volume_ratio is None or volume_ratio >= Decimal("1.0")
    if volume_ratio is None:
        reasons.append("5M tick-volume confirmation unavailable; neutral")
    elif volume_ok:
        reasons.append(f"5M tick volume confirms participation ({volume_ratio:.2f}x median)")
    else:
        reasons.append(f"5M tick volume is weak ({volume_ratio:.2f}x median)")

    confirmed = bool(aligned_events and displacement and volume_ok)

    if confirmed:
        reasons.append("5M structure, displacement and available volume confirm the thesis")
        status = "CONFIRMED"
    else:
        reasons.append("5M confirmation is incomplete, weak or conflicts with the 15M thesis")
        status = "REJECTED"

    return Confirmation5M(
        instrument=instrument,
        timeframe="5M",
        direction=setup.direction,
        status=status,
        structure_events=aligned_events,
        displacement=displacement,
        sweep=sweep,
        reasons=tuple(reasons),
    )
