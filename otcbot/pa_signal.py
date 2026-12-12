"""Live decision layer: wraps the Part 3 Master Signal Engine (4 price-action engines).

NO indicators anywhere (no EMA / RSI / MACD / ADX / ATR / Bollinger / Stochastic).
Input = raw OHLC rows from the feed ({"t","o","h","l","c"}, t = candle OPEN epoch seconds).
Signal flow (same as the backtest): decide on closed candles -> advance notice -> planned entry ->
re-validate at the planned entry time -> CONFIRMED or CANCELLED -> 2-minute expiry.
`score` is an internal setup-quality rating, NOT a probability of winning.
"""
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_SE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "signal_engine")
if _SE not in sys.path:
    sys.path.insert(0, _SE)

from engines.common import CALL, PUT, Candle  # noqa: E402
from master_signal_engine import (STATUS_CONFIRMED, STATUS_PENDING, MasterConfig,  # noqa: E402,F401
                                  MasterSignalEngine)

from . import config  # noqa: E402

STRUCT_NAME = {"up": "Bullish", "down": "Bearish"}


@dataclass
class Decision:
    direction: str = "WAIT"            # CALL | PUT | WAIT
    score: float = 0.0                 # 0-100 internal setup-quality rating (not a win probability)
    passed: List[str] = field(default_factory=list)   # confirming engines: trend / breakout / reversal / time
    reject: Optional[str] = None
    trend5: str = "Neutral"            # 5M structure
    trend15: str = "n/a"
    adx: float = 0.0                   # kept only so old DB rows / message code keep working (always 0)
    rsi: float = 0.0
    candle_t: int = 0
    entry_ts: int = 0                  # planned entry (epoch seconds)
    strategy: str = ""
    signal: Dict[str, Any] = field(default_factory=dict)


def new_master() -> MasterSignalEngine:
    return MasterSignalEngine(MasterConfig(min_score=config.PA_MIN_SCORE))


def to_candles(rows) -> List[Candle]:
    """Feed rows -> engine candles (tz-aware UTC open time). Sorted, one candle per timestamp."""
    by_t: Dict[int, Candle] = {}
    for r in rows or []:
        t = int(r["t"])
        by_t[t] = Candle(datetime.fromtimestamp(t, tz=timezone.utc), float(r["o"]), float(r["h"]),
                         float(r["l"]), float(r["c"]))
    return [by_t[k] for k in sorted(by_t)]


def drop_bad_history(candles: List[Candle], keep_recent: int = 40) -> List[Candle]:
    """Quotex can return a broken candle (open/close outside high-low) at the OLD end of a batch, which made the
    data-quality check reject the whole asset. Cut history up to it; recent candles are still checked."""
    cut = 0
    for i, c in enumerate(candles[:-keep_recent]):
        if not (c.high >= max(c.open, c.close) and c.low <= min(c.open, c.close)):
            cut = i + 1
    return candles[cut:]


def analyse(master: MasterSignalEngine, asset: str, c1_rows, c5_rows, payout: Optional[float] = None,
            now: Optional[datetime] = None) -> Decision:
    d = Decision()
    now = now or datetime.now(timezone.utc)
    if payout is not None and payout < config.MIN_PAYOUT:
        d.reject = f"payout {payout}% below minimum"
        return d
    c1, c5 = drop_bad_history(to_candles(c1_rows)), drop_bad_history(to_candles(c5_rows))
    if not c1:
        d.reject = "no 1M data"
        return d
    d.candle_t = int(c1[-1].ts.timestamp())
    sig = master.generate_signal(asset, c1, c5, now)
    if len(master.decision_log) > 200:          # the log is for debugging only: never let it grow without bound
        del master.decision_log[:-100]
    d.trend5 = STRUCT_NAME.get((sig.get("checks", {}).get("htf_structure") or {}).get("structure"), "Neutral")
    if sig["decision"] not in (CALL, PUT) or sig["status"] != STATUS_PENDING or not sig.get("planned_entry_time"):
        d.reject = sig.get("explanation") or "no setup"
        return d
    d.direction = sig["decision"]
    d.score = float(sig["score"])
    d.passed = list(sig["engine_confirmations"])
    d.entry_ts = int(datetime.fromisoformat(sig["planned_entry_time"]).timestamp())
    d.strategy = sig["strategy_name"]
    d.signal = sig
    return d


def revalidate(master: MasterSignalEngine, d: Decision, c1_rows, c5_rows,
               now: Optional[datetime] = None) -> Dict[str, Any]:
    """Entry-time check. Returns the signal dict with status CONFIRMED_AT_ENTRY or CANCELLED (+ cancel_reasons)."""
    now = now or datetime.now(timezone.utc)
    return master.revalidate_at_entry(d.signal, drop_bad_history(to_candles(c1_rows)),
                                      drop_bad_history(to_candles(c5_rows)), now)
