"""Deterministic synthetic OHLC fixtures for unit tests.

These are hand-constructed shapes that exercise code paths. They are NOT market data
and passing them says nothing about real-world profitability.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Sequence, Tuple

from engines.common import Candle

T0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
TF = 60


def mk(points: Sequence[Tuple[float, float, float, float]], start: datetime = T0, tf: int = TF) -> List[Candle]:
    return [Candle(start + timedelta(seconds=tf * i), o, h, l, c) for i, (o, h, l, c) in enumerate(points)]


def bar(o: float, c: float, uw: float = 0.00005, lw: float = 0.00005):
    return (o, max(o, c) + uw, min(o, c) - lw, c)


def legs(start: float, spec: Sequence[Tuple[int, float]], uw: float = 0.00005, lw: float = 0.00005):
    """spec = [(n_candles, total_move), ...] -> list of OHLC tuples chained close-to-open."""
    out, p = [], start
    for n, move in spec:
        step = move / n
        for _ in range(n):
            out.append(bar(p, p + step, uw, lw))
            p += step
    return out


def mirror_points(points, pivot: float = 2.0):
    """Reflect prices about pivot: bullish fixture -> bearish fixture."""
    return [(pivot - o, pivot - l, pivot - h, pivot - c) for o, h, l, c in points]


def chop(start: float, n: int, amp: float = 0.0006):
    out, p = [], start
    for i in range(n):
        tgt = start + (amp if i % 2 == 0 else -amp)
        out.append(bar(p, tgt, 0.0002, 0.0002))
        p = tgt
    return out


# ------------------------------------------------------------------ 1m fixtures
def trend_up_points():
    pts = chop(1.0000, 6, 0.0004)
    p = pts[-1][3]
    pts += legs(p, [(4, 0.0032), (2, -0.0016), (4, 0.0040), (2, -0.0018), (4, 0.0044), (3, -0.0026)])
    p = pts[-1][3]
    pts += [bar(p, p + 0.0014, 0.00005, 0.0001)]
    return pts


def sideways_points(n: int = 40):
    return chop(1.0000, n, 0.0005)


def breakout_points(variant: str = "confirmed"):
    pts = chop(1.0000, 4, 0.0003)
    top = 1.0100
    third_low = 1.0082 if variant == "confluence" else 1.0064
    zig = [1.0060, top, 1.0063, top + 0.0001, third_low, top - 0.0001]
    p = pts[-1][3]
    for z in zig:
        n = 4
        step = (z - p) / n
        for _ in range(n):
            pts.append(bar(p, p + step, 0.00005, 0.00005))
            p += step
    # p ~ top-0.0001 ; breakout candle
    if variant == "confirmed":
        pts.append(bar(p, 1.0120, 0.00005, 0.0001))                 # strong close beyond zone
        pts.append(bar(1.0120, 1.0128, 0.00005, 0.0001))            # follow-through
        pts.append((1.0128, 1.0129, 1.0104, 1.0121))                # retest holds above zone
        pts.append(bar(1.0121, 1.0130, 0.00005, 0.0001))            # confirm
    elif variant == "confluence":
        pts.append(bar(p, 1.0112, 0.00005, 0.0001))                 # strong close beyond zone
        pts.append(bar(1.0112, 1.0117, 0.00005, 0.00005))           # steady bullish follow-through
        pts.append(bar(1.0117, 1.0122, 0.00005, 0.00005))
    elif variant == "false":
        pts.append(bar(p, 1.0120, 0.00005, 0.0001))
        pts.append(bar(1.0120, 1.0126, 0.00005, 0.0001))
        pts.append(bar(1.0126, 1.0092, 0.00005, 0.0001))            # closes back inside zone
        pts.append(bar(1.0092, 1.0098, 0.00005, 0.0001))
    elif variant == "wick":
        pts.append((p, 1.0125, p - 0.0001, p + 0.0001))             # spike through, close inside
        pts.append(bar(p + 0.0001, p - 0.0003))
        pts.append(bar(p - 0.0003, p - 0.0007))
        pts.append(bar(p - 0.0007, p - 0.0011))
    return pts


def reversal_points(variant: str = "confirmed"):
    pts = chop(1.0300, 8, 0.0004)
    p = pts[-1][3]
    # downtrend: lower highs / lower lows, then bounce and a retest dip (confirms a swing low)
    pts += legs(p, [(4, -0.0048), (2, 0.0020), (4, -0.0052), (2, 0.0018), (4, -0.0046)])
    pts += legs(pts[-1][3], [(3, 0.0020), (2, -0.0018)])
    p = pts[-1][3]
    if variant == "confirmed":
        # liquidity sweep: spike below the prior swing low, close back above it, long lower wick
        pts.append((p, p + 0.0009, p - 0.0020, p + 0.0008))
        q = p + 0.0008
        pts.append(bar(q, q + 0.0010, 0.00005, 0.00005))
        q += 0.0010
        pts.append(bar(q, q + 0.0020, 0.00005, 0.00005))              # CHOCH: close above last lower-high
        q += 0.0020
        pts.append(bar(q, q + 0.0004, 0.00005, 0.00005))              # completed candle holds
    elif variant == "no_confirm":
        pts.append((p, p + 0.0009, p - 0.0020, p + 0.0008))
        q = p + 0.0008
        pts.append(bar(q, q + 0.0004, 0.00005, 0.00005))
        pts.append(bar(q + 0.0004, q + 0.0001, 0.00005, 0.00005))
        pts.append(bar(q + 0.0001, q + 0.0003, 0.00005, 0.00005))
    elif variant == "big_move_only":
        pts += legs(p, [(3, -0.0060)])
    return pts


def time_expansion_points():
    pts = chop(1.0000, 22, 0.0004)
    p = pts[-1][3]
    # compression: tiny ranges drifting slightly up
    for i in range(6):
        pts.append((p, p + 0.00022, p - 0.00004, p + 0.00018))
        p += 0.00018
    # sudden expansion bar closing above the compression highs
    pts.append(bar(p, p + 0.0014, 0.00005, 0.00005))
    return pts


def steady_up_points():
    pts = chop(1.0000, 20, 0.0003)
    p = pts[-1][3]
    pts += legs(p, [(10, 0.0070)], 0.00008, 0.00008)
    return pts


def aligned_5m_up(now: datetime):
    """5m candles in a clean HH/HL uptrend ending just before `now`."""
    n = 30
    end = now.replace(second=0, microsecond=0)
    end = end - timedelta(minutes=end.minute % 5)
    start = end - timedelta(minutes=5 * n)
    pts, p = [], 1.0000
    spec = []
    for k in range(n // 6):
        spec += [(3, 0.0030), (3, -0.0012)]
    for cnt, move in spec:
        step = move / cnt
        for _ in range(cnt):
            pts.append(bar(p, p + step, 0.0001, 0.0001))
            p += step
    return mk(pts[:n], start, 300)


def aligned_5m_down(now: datetime):
    c = aligned_5m_up(now)
    return [Candle(x.ts, 2 - x.open, 2 - x.low, 2 - x.high, 2 - x.close) for x in c]


def aligned_5m_flat(now: datetime):
    n = 30
    end = now.replace(second=0, microsecond=0)
    end = end - timedelta(minutes=end.minute % 5)
    start = end - timedelta(minutes=5 * n)
    return mk(chop(1.0, n, 0.0004), start, 300)


def align_to_now(points, now: datetime, tf: int = TF):
    """Time-stamp candles so the final one has JUST closed at `now` (+2s feed lag)."""
    last_open = now - timedelta(seconds=tf + 2)
    start = last_open - timedelta(seconds=tf * (len(points) - 1))
    return mk(points, start, tf)


def pad_front(points, total: int = 45):
    """Prepend neutral chop so data-quality minimum counts are met."""
    need = max(0, total - len(points))
    return chop(points[0][0], need, 0.0003) + list(points) if need else list(points)
