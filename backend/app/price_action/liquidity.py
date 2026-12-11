"""Liquidity sweep: a wick takes out a confirmed swing level but the candle closes back inside (stop run)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .candle import Candle
from .swings import Swing


@dataclass(frozen=True)
class LiquiditySweep:
    index: int
    ts: int
    side: str       # 'buy_side' (swing high taken) | 'sell_side' (swing low taken)
    implied: str    # 'bearish' after a buy-side sweep, 'bullish' after a sell-side sweep
    level: float
    swing_index: int
    penetration: float  # how far the wick went beyond the level


def detect_liquidity_sweeps(candles: Sequence[Candle], swings: Sequence[Swing]) -> list[LiquiditySweep]:
    """Each swing can be consumed once: by a sweep (wick beyond, close back inside) or by a close beyond (a break,
    which is structure, not a sweep). Only swings already confirmed before the candle are considered."""
    pending: list[Swing] = []
    by_conf: dict[int, list[Swing]] = {}
    for s in swings:
        by_conf.setdefault(s.confirmed_at, []).append(s)
    out: list[LiquiditySweep] = []
    for i, c in enumerate(candles):
        for s in list(pending):
            if s.kind == "high" and c.h > s.price:
                if c.c < s.price:
                    out.append(LiquiditySweep(i, c.ts, "buy_side", "bearish", s.price, s.index, c.h - s.price))
                pending.remove(s)
            elif s.kind == "low" and c.l < s.price:
                if c.c > s.price:
                    out.append(LiquiditySweep(i, c.ts, "sell_side", "bullish", s.price, s.index, s.price - c.l))
                pending.remove(s)
        pending.extend(by_conf.get(i, ()))
    return out
