"""ORM models. Every table is prefixed `pa_` so it can never collide with the legacy bot's tables
(users, settings, signals, errors, backtests, schema_version) if both share one DATABASE_URL."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, DateTime, Float, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

JsonType = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CandleRecord(Base):
    __tablename__ = "pa_candles"
    __table_args__ = (
        UniqueConstraint("asset", "timeframe_sec", "ts", name="uq_pa_candles_asset_tf_ts"),
        Index("ix_pa_candles_asset_tf_ts", "asset", "timeframe_sec", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    ts: Mapped[int] = mapped_column(BigInteger, nullable=False)  # candle OPEN time, epoch seconds (UTC)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class AnalysisSnapshot(Base):
    __tablename__ = "pa_analysis_snapshots"
    __table_args__ = (Index("ix_pa_snapshots_asset_tf_candle_ts", "asset", "timeframe_sec", "candle_ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    candle_ts: Mapped[int] = mapped_column(BigInteger, nullable=False)  # open time of the last analysed candle
    structure_state: Mapped[str] = mapped_column(String(32), nullable=False)
    trend: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict] = mapped_column(JsonType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
