"""Retest: after a structure break, price returns to the broken level and either holds it or fails."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .candle import Candle
from .structure import StructureBreak


@dataclass(frozen=True)
class Retest:
    break_index: int
    index: int
    direction: str  # direction of the original break
    level: float
    status: str     # 'held' | 'failed'


def detect_retests(candles: Sequence[Candle], breaks: Sequence[StructureBreak], tol: float,
                   max_bars: int = 10) -> list[Retest]:
    out: list[Retest] = []
    n = len(candles)
    for b in breaks:
        for j in range(b.index + 1, min(n, b.index + 1 + max_bars)):
            c = candles[j]
            if b.direction == "bullish":
                if c.c < b.level - tol:
                    out.append(Retest(b.index, j, b.direction, b.level, "failed"))
                    break
                if c.l <= b.level + tol:
                    out.append(Retest(b.index, j, b.direction, b.level, "held"))
                    break
            else:
                if c.c > b.level + tol:
                    out.append(Retest(b.index, j, b.direction, b.level, "failed"))
                    break
                if c.h >= b.level - tol:
                    out.append(Retest(b.index, j, b.direction, b.level, "held"))
                    break
    return out
