"""Displacement: an unusually large, decisive, one-directional candle (relative to recent raw candle bodies)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from .candle import Candle, candle_metrics


def reference_body(candles: Sequence[Candle]) -> float:
    """Median raw candle body of a window (falls back to median range, then a tiny epsilon)."""
    if not candles:
        return 1e-12
    b = median(abs(c.c - c.o) for c in candles)
    if b > 0:
        return b
    r = median(c.h - c.l for c in candles)
    return r if r > 0 else 1e-12


@dataclass(frozen=True)
class Displacement:
    index: int
    ts: int
    direction: str     # bullish | bearish
    body: float
    size_ratio: float  # body / median body of the previous `lookback` candles
    body_ratio: float  # body / range
    run_length: int    # consecutive same-direction decisive candles ending here


def detect_displacement(candles: Sequence[Candle], lookback: int = 20, min_body_ratio: float = 0.6,
                        size_mult: float = 1.8, min_close_pos: float = 0.7, min_history: int = 5) -> list[Displacement]:
    out: list[Displacement] = []
    for i, c in enumerate(candles):
        hist = candles[max(0, i - lookback):i]
        if len(hist) < min_history:
            continue
        m = candle_metrics(c)
        if m.direction == "doji" or m.body_ratio < min_body_ratio:
            continue
        ref = reference_body(hist)
        if m.body < size_mult * ref:
            continue
        if m.direction == "bullish" and m.close_position < min_close_pos:
            continue
        if m.direction == "bearish" and m.close_position > 1 - min_close_pos:
            continue
        run = 1
        for j in range(i - 1, -1, -1):
            mj = candle_metrics(candles[j])
            if mj.direction == m.direction and mj.body_ratio >= 0.5:
                run += 1
            else:
                break
        out.append(Displacement(i, c.ts, m.direction, m.body, m.body / ref, m.body_ratio, run))
    return out
