"""Small async repository helpers (portable across PostgreSQL and SQLite)."""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AnalysisSnapshot, CandleRecord
from app.price_action.candle import Candle


async def save_candles(session: AsyncSession, asset: str, timeframe_sec: int, candles: Sequence[Candle]) -> int:
    """Insert candles that are not stored yet (unique on asset+timeframe+ts). Returns number inserted."""
    if not candles:
        return 0
    lo, hi = min(c.ts for c in candles), max(c.ts for c in candles)
    existing = set((await session.execute(
        select(CandleRecord.ts).where(CandleRecord.asset == asset, CandleRecord.timeframe_sec == timeframe_sec,
                                      CandleRecord.ts >= lo, CandleRecord.ts <= hi))).scalars())
    new = [c for c in candles if c.ts not in existing]
    seen: set[int] = set()
    for c in new:
        if c.ts in seen:
            continue
        seen.add(c.ts)
        session.add(CandleRecord(asset=asset, timeframe_sec=timeframe_sec, ts=c.ts, open=c.o, high=c.h,
                                 low=c.l, close=c.c, volume=c.v))
    await session.commit()
    return len(seen)


async def load_candles(session: AsyncSession, asset: str, timeframe_sec: int, limit: int = 200) -> list[Candle]:
    rows = (await session.execute(
        select(CandleRecord).where(CandleRecord.asset == asset, CandleRecord.timeframe_sec == timeframe_sec)
        .order_by(CandleRecord.ts.desc()).limit(limit))).scalars().all()
    return [Candle(ts=r.ts, o=r.open, h=r.high, l=r.low, c=r.close, v=r.volume) for r in reversed(rows)]


async def save_snapshot(session: AsyncSession, asset: str, timeframe_sec: int, candle_ts: int,
                        structure_state: str, trend: str, payload: dict) -> AnalysisSnapshot:
    snap = AnalysisSnapshot(asset=asset, timeframe_sec=timeframe_sec, candle_ts=candle_ts,
                            structure_state=structure_state, trend=trend, payload=payload)
    session.add(snap)
    await session.commit()
    return snap
