"""Support / resistance zones: clusters of swing highs (resistance) and swing lows (support).
Zone width tolerance is a fraction of the analysed window's high-low span (pure price geometry)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .candle import Candle
from .swings import Swing


@dataclass(frozen=True)
class Zone:
    kind: str  # 'support' | 'resistance'
    low: float
    high: float
    touches: int
    first_index: int
    last_index: int

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2

    def contains(self, price: float, tol: float = 0.0) -> bool:
        return self.low - tol <= price <= self.high + tol


def price_span(candles: Sequence[Candle]) -> float:
    return (max(c.h for c in candles) - min(c.l for c in candles)) if candles else 0.0


def find_zones(swings: Sequence[Swing], tol: float, min_touches: int = 2) -> list[Zone]:
    zones: list[Zone] = []
    for kind, sw_kind in (("resistance", "high"), ("support", "low")):
        pts = sorted((s for s in swings if s.kind == sw_kind), key=lambda s: s.price)
        cluster: list[Swing] = []
        for s in pts + [None]:  # sentinel flushes the last cluster
            if s is not None and (not cluster or s.price - cluster[0].price <= tol):
                cluster.append(s)
                continue
            if len(cluster) >= min_touches:
                zones.append(Zone(kind, min(x.price for x in cluster), max(x.price for x in cluster), len(cluster),
                                  min(x.index for x in cluster), max(x.index for x in cluster)))
            cluster = [s] if s is not None else []
    return sorted(zones, key=lambda z: z.mid)


def nearest_zone(zones: Sequence[Zone], price: float, kind: str | None = None) -> Zone | None:
    cands = [z for z in zones if kind is None or z.kind == kind]
    return min(cands, key=lambda z: 0.0 if z.contains(price) else min(abs(price - z.low), abs(price - z.high)),
               default=None)
