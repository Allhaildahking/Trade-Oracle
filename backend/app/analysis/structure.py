"""Deterministic swing, BOS, and CHoCH detection."""

from __future__ import annotations

from collections import defaultdict

from app.models.market import Candle
from app.models.structure import StructureEvent, StructureSnapshot, SwingPoint


def detect_swings(
    candles: list[Candle],
    *,
    left: int = 2,
    right: int = 2,
) -> tuple[SwingPoint, ...]:
    """Detect local highs/lows and record when each pivot becomes knowable."""
    if left < 1 or right < 1:
        raise ValueError("left and right must be positive")

    ordered = sorted(candles, key=lambda candle: candle.timestamp)
    swings: list[SwingPoint] = []

    for index in range(left, len(ordered) - right):
        candle = ordered[index]
        window = ordered[index - left : index + right + 1]

        if candle.high >= max(item.high for item in window):
            swings.append(SwingPoint(
                instrument=candle.instrument,
                timeframe=candle.timeframe,
                timestamp=candle.timestamp,
                price=candle.high,
                kind="HIGH",
                index=index,
                confirmation_index=index + right,
            ))
        if candle.low <= min(item.low for item in window):
            swings.append(SwingPoint(
                instrument=candle.instrument,
                timeframe=candle.timeframe,
                timestamp=candle.timestamp,
                price=candle.low,
                kind="LOW",
                index=index,
                confirmation_index=index + right,
            ))

    return tuple(sorted(swings, key=lambda swing: (swing.index, swing.kind)))


def _confirmation_index(swing: SwingPoint) -> int:
    # Legacy manually constructed swings use the detector's default 2-bar window.
    return swing.confirmation_index if swing.confirmation_index is not None else swing.index + 2


def _prior_trend(swings: list[SwingPoint]) -> str | None:
    highs = [swing for swing in swings if swing.kind == "HIGH"]
    lows = [swing for swing in swings if swing.kind == "LOW"]

    if len(highs) >= 2 and len(lows) >= 2:
        higher_high = highs[-1].price > highs[-2].price
        higher_low = lows[-1].price > lows[-2].price
        lower_high = highs[-1].price < highs[-2].price
        lower_low = lows[-1].price < lows[-2].price
        if higher_high and higher_low:
            return "BULLISH"
        if lower_high and lower_low:
            return "BEARISH"
    return None


def detect_structure(
    candles: list[Candle],
    swings: tuple[SwingPoint, ...] | None = None,
) -> StructureSnapshot:
    """Detect close-confirmed BOS/CHoCH without using unconfirmed future pivots.

    A pivot is available only after its right-hand confirmation candles have
    closed. It can influence structure from the following candle onward.
    """
    ordered = sorted(candles, key=lambda candle: candle.timestamp)
    detected_swings = swings if swings is not None else detect_swings(ordered)
    swings_by_confirmation_index: dict[int, list[SwingPoint]] = defaultdict(list)

    for swing in detected_swings:
        swings_by_confirmation_index[_confirmation_index(swing)].append(swing)

    available: list[SwingPoint] = []
    events: list[StructureEvent] = []
    broken: set[tuple[int, str]] = set()

    for index, candle in enumerate(ordered):
        # Only pivots confirmed by a prior completed candle are usable now.
        available.extend(swings_by_confirmation_index.get(index - 1, []))
        candidates = [
            swing for swing in available
            if (swing.index, swing.kind) not in broken
        ]
        if not candidates:
            continue

        prior_trend = _prior_trend(available)
        high_breaks = [
            swing for swing in candidates
            if candle.close > swing.price and swing.kind == "HIGH"
        ]
        low_breaks = [
            swing for swing in candidates
            if candle.close < swing.price and swing.kind == "LOW"
        ]

        if high_breaks:
            swing = max(high_breaks, key=lambda item: item.index)
            kind = "CHoCH" if prior_trend == "BEARISH" else "BOS"
            events.append(StructureEvent(
                instrument=candle.instrument,
                timeframe=candle.timeframe,
                timestamp=candle.timestamp,
                price=candle.close,
                kind=kind,
                direction="BULLISH",
                broken_swing=swing,
            ))
            broken.add((swing.index, swing.kind))

        if low_breaks:
            swing = max(low_breaks, key=lambda item: item.index)
            kind = "CHoCH" if prior_trend == "BULLISH" else "BOS"
            events.append(StructureEvent(
                instrument=candle.instrument,
                timeframe=candle.timeframe,
                timestamp=candle.timestamp,
                price=candle.close,
                kind=kind,
                direction="BEARISH",
                broken_swing=swing,
            ))
            broken.add((swing.index, swing.kind))

    return StructureSnapshot(swings=detected_swings, events=tuple(events))
