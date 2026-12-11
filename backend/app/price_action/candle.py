"""OHLC candle model, validation, completed-candle detection, body/wick maths and candle structure.
Raw price only - no indicators."""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


class Candle(BaseModel):
    """One candle. `ts` is the OPEN time in epoch seconds (UTC)."""
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    ts: int = Field(validation_alias=AliasChoices("ts", "t"), ge=0)
    o: float = Field(validation_alias=AliasChoices("o", "open"))
    h: float = Field(validation_alias=AliasChoices("h", "high"))
    l: float = Field(validation_alias=AliasChoices("l", "low"))
    c: float = Field(validation_alias=AliasChoices("c", "close"))
    v: float | None = Field(default=None, validation_alias=AliasChoices("v", "volume"))

    @model_validator(mode="after")
    def _check_ohlc(self) -> "Candle":
        vals = (self.o, self.h, self.l, self.c)
        if not all(math.isfinite(x) for x in vals):
            raise ValueError("OHLC values must be finite numbers")
        if min(vals) <= 0:
            raise ValueError("OHLC prices must be > 0")
        if self.h < max(self.o, self.c, self.l):
            raise ValueError("high is below open/close/low")
        if self.l > min(self.o, self.c, self.h):
            raise ValueError("low is above open/close/high")
        return self


def parse_candles(rows: Iterable[Mapping | Candle]) -> list[Candle]:
    """Validate raw rows ({'t'|'ts','o','h','l','c'}) into Candle objects. Raises ValueError on a bad row."""
    out: list[Candle] = []
    for i, r in enumerate(rows):
        if isinstance(r, Candle):
            out.append(r)
            continue
        try:
            out.append(Candle.model_validate(r))
        except ValueError as exc:
            raise ValueError(f"invalid candle at position {i}: {exc}") from exc
    return out


def check_series(candles: Sequence[Candle], interval_sec: int = 60) -> list[str]:
    """Return human-readable problems: out-of-order, duplicate, misaligned timestamps and gaps."""
    issues: list[str] = []
    for i, c in enumerate(candles):
        if interval_sec > 0 and c.ts % interval_sec != 0:
            issues.append(f"misaligned timestamp at index {i}")
        if i == 0:
            continue
        d = c.ts - candles[i - 1].ts
        if d == 0:
            issues.append(f"duplicate candle at index {i}")
        elif d < 0:
            issues.append(f"out-of-order candle at index {i}")
        elif d != interval_sec:
            issues.append(f"gap of {d // interval_sec - 1} missing candle(s) before index {i}" if d % interval_sec == 0
                          else f"irregular spacing at index {i}")
    return issues


def is_completed(c: Candle, now: float, interval_sec: int = 60) -> bool:
    """A candle is completed only once its whole interval has elapsed."""
    return c.ts + interval_sec <= now


def completed_only(candles: Sequence[Candle], now: float | None, interval_sec: int = 60) -> list[Candle]:
    """Drop the still-forming candle(s). With now=None the caller asserts all candles are closed."""
    if now is None:
        return list(candles)
    return [c for c in candles if is_completed(c, now, interval_sec)]


@dataclass(frozen=True)
class CandleMetrics:
    body: float
    range: float
    upper_wick: float
    lower_wick: float
    body_ratio: float      # body / range
    upper_ratio: float     # upper wick / range
    lower_ratio: float     # lower wick / range
    close_position: float  # 0 = closed at the low, 1 = closed at the high
    direction: str         # 'bullish' | 'bearish' | 'doji'


def candle_metrics(c: Candle) -> CandleMetrics:
    rng = c.h - c.l
    body = abs(c.c - c.o)
    upper = c.h - max(c.o, c.c)
    lower = min(c.o, c.c) - c.l
    if rng > 0:
        br, ur, lr, cp = body / rng, upper / rng, lower / rng, (c.c - c.l) / rng
    else:
        br = ur = lr = 0.0
        cp = 0.5
    direction = "bullish" if c.c > c.o else "bearish" if c.c < c.o else "doji"
    return CandleMetrics(body, rng, upper, lower, br, ur, lr, cp, direction)


@dataclass(frozen=True)
class CandleStructure:
    direction: str  # bullish | bearish | doji
    shape: str      # marubozu | full_body | spinning_top | doji | long_lower_wick | long_upper_wick
    metrics: CandleMetrics


def candle_structure(c: Candle, *, doji_ratio: float = 0.1, marubozu_ratio: float = 0.9,
                     wick_ratio: float = 0.5, spinning_ratio: float = 0.3) -> CandleStructure:
    m = candle_metrics(c)
    if m.range == 0:
        shape = "doji"
    elif m.body_ratio >= marubozu_ratio:
        shape = "marubozu"
    elif m.lower_ratio >= wick_ratio and m.lower_ratio > m.upper_ratio:
        shape = "long_lower_wick"
    elif m.upper_ratio >= wick_ratio and m.upper_ratio > m.lower_ratio:
        shape = "long_upper_wick"
    elif m.body_ratio <= doji_ratio:
        shape = "doji"
    elif m.body_ratio < spinning_ratio:
        shape = "spinning_top"
    else:
        shape = "full_body"
    return CandleStructure(m.direction, shape, m)
