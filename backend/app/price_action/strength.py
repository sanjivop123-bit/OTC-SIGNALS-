"""Candle strength and movement speed from raw candle geometry."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean

from .candle import Candle, candle_metrics
from .displacement import reference_body


@dataclass(frozen=True)
class CandleStrength:
    direction: str
    score: float  # 0..100
    label: str    # weak | moderate | strong


def candle_strength(c: Candle, ref_body: float) -> CandleStrength:
    """Blend of body/range ratio, close location in the candle's direction, and size vs a reference body."""
    m = candle_metrics(c)
    if m.direction == "doji":
        return CandleStrength("doji", 0.0, "weak")
    dir_close = m.close_position if m.direction == "bullish" else 1 - m.close_position
    size = min((m.body / ref_body) / 2, 1.0) if ref_body > 0 else 0.0
    score = round(100 * (0.4 * m.body_ratio + 0.3 * dir_close + 0.3 * size), 1)
    return CandleStrength(m.direction, score, "weak" if score < 35 else "moderate" if score < 65 else "strong")


@dataclass(frozen=True)
class MovementProfile:
    direction: str          # up | down | flat
    net_move: float         # close-to-close change over the window
    speed_per_candle: float
    speed_ratio: float      # |speed| / median body of the lookback
    same_direction_count: int
    pace: str               # accelerating | steady | decelerating


def movement_speed(candles: Sequence[Candle], n: int = 5, ref_lookback: int = 30) -> MovementProfile:
    if len(candles) < 3:
        return MovementProfile("flat", 0.0, 0.0, 0.0, 0, "steady")
    n = max(2, min(n, len(candles) - 1))
    closes = [c.c for c in candles[-(n + 1):]]
    deltas = [b - a for a, b in zip(closes, closes[1:])]
    net = closes[-1] - closes[0]
    speed = net / n
    ref = reference_body(candles[-ref_lookback:])
    direction = "up" if net > 0 else "down" if net < 0 else "flat"
    sign = 1 if net > 0 else -1 if net < 0 else 0
    run = 0
    for c in reversed(candles):
        d = c.c - c.o
        if sign and d * sign > 0:
            run += 1
        else:
            break
    half = len(deltas) // 2
    first, second = mean(deltas[:half]), mean(deltas[half:])
    accel = (second - first) * sign
    thresh = 0.1 * abs(speed)
    pace = "steady" if sign == 0 else "accelerating" if accel > thresh else "decelerating" if accel < -thresh else "steady"
    return MovementProfile(direction, net, speed, abs(speed) / ref, run, pace)
