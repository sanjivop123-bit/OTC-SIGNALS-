"""Market data provider interface. Real providers (e.g. the Quotex adapter) are integrated in Part 3;
this part only defines the contract plus an in-memory implementation used by tests."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from app.price_action.candle import Candle


class MarketDataError(RuntimeError):
    pass


class MarketDataProvider(ABC):
    @abstractmethod
    async def list_assets(self) -> list[str]:
        """Asset symbols the provider can serve."""

    @abstractmethod
    async def get_candles(self, asset: str, timeframe_sec: int, count: int) -> list[Candle]:
        """Most recent `count` candles, oldest first. May include the still-forming candle;
        callers must filter with price_action.candle.completed_only()."""

    async def close(self) -> None:  # optional hook
        return None


class InMemoryProvider(MarketDataProvider):
    def __init__(self, data: dict[tuple[str, int], Sequence[Candle]] | None = None):
        self._data = {k: list(v) for k, v in (data or {}).items()}

    async def list_assets(self) -> list[str]:
        return sorted({a for a, _ in self._data})

    async def get_candles(self, asset: str, timeframe_sec: int, count: int) -> list[Candle]:
        try:
            rows = self._data[(asset, timeframe_sec)]
        except KeyError as exc:
            raise MarketDataError(f"no data for {asset} @ {timeframe_sec}s") from exc
        return list(rows[-count:]) if count > 0 else []
