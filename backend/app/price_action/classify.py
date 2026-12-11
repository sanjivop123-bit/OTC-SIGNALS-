"""Raw price-structure classification and sideways-market detection (swings, breaks and price span only)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median

from .candle import Candle
from .structure import LabeledSwing, StructureBreak, trend_from_labels
from .zones import price_span


@dataclass(frozen=True)
class SidewaysResult:
    is_sideways: bool
    drift_ratio: float  # |net drift| / window span
    reasons: list[str] = field(default_factory=list)


def detect_sideways(candles: Sequence[Candle], labeled: Sequence[LabeledSwing], breaks: Sequence[StructureBreak],
                    window: int = 30, drift_frac: float = 0.3, min_candles: int = 15) -> SidewaysResult:
    """Sideways when, over the last `window` candles: net drift is a small share of the span, swings do not form a
    HH+HL or LH+LL sequence, and there is no structure break inside the window."""
    w = list(candles[-window:])
    if len(w) < min_candles:
        return SidewaysResult(False, 0.0, ["insufficient data"])
    span = price_span(w)
    if span <= 0:
        return SidewaysResult(True, 0.0, ["flat price"])
    start = len(candles) - len(w)
    third = len(w) // 3  # median of each end, so the phase of an oscillation does not look like drift
    drift = abs(median(c.c for c in w[-third:]) - median(c.c for c in w[:third])) / span
    recent = [x for x in labeled if x.swing.index >= start]
    highs = [x.label for x in recent if x.swing.kind == "high"]
    lows = [x.label for x in recent if x.swing.kind == "low"]
    seq_up = len(highs) >= 1 and len(lows) >= 1 and highs[-1] == "HH" and lows[-1] == "HL"
    seq_down = len(highs) >= 1 and len(lows) >= 1 and highs[-1] == "LH" and lows[-1] == "LL"
    broke = [b for b in breaks if b.index >= start]
    reasons: list[str] = []
    if drift >= drift_frac:
        reasons.append("net drift too large")
    if seq_up or seq_down:
        reasons.append("swing sequence is directional")
    if broke:
        reasons.append("structure break in window")
    if reasons:
        return SidewaysResult(False, drift, reasons)
    return SidewaysResult(True, drift, ["small drift", "no directional swing sequence", "no structure break"])


@dataclass(frozen=True)
class StructureClassification:
    state: str   # uptrend | downtrend | sideways | bullish_transition | bearish_transition | range | insufficient_data
    trend: str   # from swing labels: uptrend | downtrend | range | unknown
    last_event: dict | None
    reasons: list[str]


def classify_structure(candles: Sequence[Candle], labeled: Sequence[LabeledSwing], breaks: Sequence[StructureBreak],
                       sideways: SidewaysResult, min_candles: int = 30, transition_bars: int = 10) -> StructureClassification:
    trend = trend_from_labels(labeled)
    last = breaks[-1] if breaks else None
    ev = None if last is None else {"kind": last.kind, "direction": last.direction, "level": last.level, "index": last.index}
    if len(candles) < min_candles:
        return StructureClassification("insufficient_data", trend, ev, [f"need >= {min_candles} candles"])
    if sideways.is_sideways:
        return StructureClassification("sideways", trend, ev, sideways.reasons)
    n = len(candles)
    if last is not None and last.kind == "CHOCH" and n - 1 - last.index <= transition_bars:
        state = "bullish_transition" if last.direction == "bullish" else "bearish_transition"
        return StructureClassification(state, trend, ev, [f"recent CHOCH {last.direction}"])
    if trend in ("uptrend", "downtrend"):
        return StructureClassification(trend, trend, ev, ["swing sequence " + ("HH+HL" if trend == "uptrend" else "LH+LL")])
    return StructureClassification("range", trend, ev, ["mixed swing sequence"])
