"""Market structure: HH/HL/LH/LL labelling, trend from swing sequence, BOS and CHOCH (close-based)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from .candle import Candle
from .swings import Swing


@dataclass(frozen=True)
class LabeledSwing:
    swing: Swing
    label: str  # HH | LH | EH | HL | LL | EL | H0 | L0 (first of its kind)


def label_swings(swings: Sequence[Swing], eq_tol: float = 0.0) -> list[LabeledSwing]:
    """Compare every swing with the previous swing of the same kind. |diff| <= eq_tol counts as equal."""
    prev: dict[str, Swing] = {}
    out: list[LabeledSwing] = []
    for s in swings:
        p = prev.get(s.kind)
        if p is None:
            label = "H0" if s.kind == "high" else "L0"
        else:
            d = s.price - p.price
            if abs(d) <= eq_tol:
                label = "EH" if s.kind == "high" else "EL"
            elif s.kind == "high":
                label = "HH" if d > 0 else "LH"
            else:
                label = "HL" if d > 0 else "LL"
        out.append(LabeledSwing(s, label))
        prev[s.kind] = s
    return out


def trend_from_labels(labeled: Sequence[LabeledSwing]) -> str:
    """'uptrend' (latest high is HH and latest low is HL), 'downtrend' (LH + LL), 'range' (mixed/equal),
    'unknown' (fewer than two highs or two lows)."""
    hi = [x.label for x in labeled if x.swing.kind == "high"]
    lo = [x.label for x in labeled if x.swing.kind == "low"]
    if len(hi) < 2 or len(lo) < 2:
        return "unknown"
    if hi[-1] == "HH" and lo[-1] == "HL":
        return "uptrend"
    if hi[-1] == "LH" and lo[-1] == "LL":
        return "downtrend"
    return "range"


@dataclass(frozen=True)
class StructureBreak:
    kind: str       # 'BOS' (break with the prevailing direction) | 'CHOCH' (first break against it)
    direction: str  # 'bullish' | 'bearish'
    index: int      # candle whose CLOSE broke the level
    ts: int
    level: float
    swing_index: int
    close: float


def detect_structure_breaks(candles: Sequence[Candle], swings: Sequence[Swing]) -> list[StructureBreak]:
    """Walk candles in order. A swing becomes usable only at its `confirmed_at` candle. A candle CLOSE beyond the
    latest unbroken swing high/low is a break (wicks alone never count). The first break sets the trend (BOS);
    later breaks in the same direction are BOS, a break against the trend is CHOCH and flips the trend."""
    by_conf: dict[int, list[Swing]] = defaultdict(list)
    for s in swings:
        by_conf[s.confirmed_at].append(s)
    last_high: Swing | None = None
    last_low: Swing | None = None
    trend: str | None = None
    events: list[StructureBreak] = []
    for i, c in enumerate(candles):
        if last_high is not None and c.c > last_high.price:
            kind = "CHOCH" if trend == "bearish" else "BOS"
            events.append(StructureBreak(kind, "bullish", i, c.ts, last_high.price, last_high.index, c.c))
            trend, last_high = "bullish", None
        if last_low is not None and c.c < last_low.price:
            kind = "CHOCH" if trend == "bullish" else "BOS"
            events.append(StructureBreak(kind, "bearish", i, c.ts, last_low.price, last_low.index, c.c))
            trend, last_low = "bearish", None
        for s in by_conf.get(i, ()):
            if s.kind == "high":
                last_high = s
            else:
                last_low = s
    return events
