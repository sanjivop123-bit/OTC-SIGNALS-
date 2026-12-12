"""Confirmed fractal swing highs/lows from raw highs and lows (no future data is used for confirmation)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .candle import Candle


@dataclass(frozen=True)
class Swing:
    index: int
    ts: int
    kind: str          # 'high' | 'low'
    price: float
    confirmed_at: int  # index of the candle whose close confirms the swing (index + right)


def find_swings(candles: Sequence[Candle], left: int = 2, right: int = 2) -> list[Swing]:
    """A swing high has a strictly higher high than `left` candles before it and a high >= each of
    `right` candles after it (mirror for swing lows). The last `right` candles can never be swings yet."""
    if left < 1 or right < 1:
        raise ValueError("left and right must be >= 1")
    out: list[Swing] = []
    n = len(candles)
    for i in range(left, n - right):
        hi, lo = candles[i].h, candles[i].l
        if (all(hi > candles[j].h for j in range(i - left, i))
                and all(hi >= candles[j].h for j in range(i + 1, i + right + 1))):
            out.append(Swing(i, candles[i].ts, "high", hi, i + right))
        if (all(lo < candles[j].l for j in range(i - left, i))
                and all(lo <= candles[j].l for j in range(i + 1, i + right + 1))):
            out.append(Swing(i, candles[i].ts, "low", lo, i + right))
    return out
