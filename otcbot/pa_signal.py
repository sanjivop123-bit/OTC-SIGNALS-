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
    strong_solo: bool = False          # strong breakout/reversal: 5M may be flat (never opposite)
    signal: Dict[str, Any] = field(default_factory=dict)


def _new_master_all() -> MasterSignalEngine:
    import os
    kw = dict(min_score=config.PA_MIN_SCORE, advance_notice_seconds=config.ADVANCE_NOTICE_SEC,
              min_engine_strength=float(os.getenv("PA_ENGINE_STRENGTH", "55")),
              min_confirmations=int(os.getenv("PA_MIN_CONFIRM", "2")),
              strong_solo_strength=float(os.getenv("PA_STRONG_SOLO", "80")))
    if os.getenv("PA_RELAX", "0") == "1":  # temporary looser pattern rules; unset/0 = original strategy
        from engines.trend_engine import TrendConfig
        from engines.breakout_engine import BreakoutConfig
        from engines.reversal_engine import ReversalConfig
        kw["engine_configs"] = {
            "trend": TrendConfig(min_leg_span_mult=1.5, min_body_ratio=0.45, max_signal_wick_ratio=0.45,
                                 pullback_min=0.15, pullback_max=0.75, displacement_mult=1.1),
            "breakout": BreakoutConfig(min_body_ratio=0.50, max_breakout_wick_ratio=0.35,
                                       displacement_mult=1.1, max_candles_after_break=8),
            "reversal": ReversalConfig(min_prior_leg_span_mult=1.8, min_sweep_wick_ratio=0.30,
                                       choch_min_body_ratio=0.45, choch_displacement_mult=1.0)}
    return MasterSignalEngine(MasterConfig(**kw))


def to_candles(rows) -> List[Candle]:
    """Feed rows -> engine candles (tz-aware UTC open time). Sorted, one candle per timestamp."""
    by_t: Dict[int, Candle] = {}
    for r in rows or []:
        t = int(r["t"])
        by_t[t] = Candle(datetime.fromtimestamp(t, tz=timezone.utc), float(r["o"]), float(r["h"]),
                         float(r["l"]), float(r["c"]))
    return [by_t[k] for k in sorted(by_t)]


HTF_SEC = 300
HTF_MIN_BARS = 30


def _from_1m(c1_rows) -> List[dict]:
    """Newest unbroken run of complete 5M candles built from 1M rows (a bucket needs all five minutes)."""
    buckets: Dict[int, dict] = {}
    for r in c1_rows or []:
        buckets.setdefault(int(r["t"]) // HTF_SEC * HTF_SEC, {})[int(r["t"])] = r
    out: List[dict] = []
    for t in sorted(buckets, reverse=True):
        m = [buckets[t][k] for k in sorted(buckets[t])]
        if len(m) != 5 or (out and out[-1]["t"] - t != HTF_SEC):
            if out:
                break
            continue          # the newest bucket is usually still forming
        out.append({"t": t, "o": m[0]["o"], "h": max(x["h"] for x in m),
                    "l": min(x["l"] for x in m), "c": m[-1]["c"]})
    return out[::-1]


def best_htf(c1_rows, c5_rows) -> List[dict]:
    """Broker 5M candles, unless they are missing / lagging / have holes: then the same candles built from 1M."""
    built = _from_1m(c1_rows)
    if len(built) < HTF_MIN_BARS:
        return c5_rows
    if not c5_rows or c5_rows[-1]["t"] < built[-1]["t"]:
        return built
    tail = c5_rows[-40:]
    if any(b["t"] - a["t"] != HTF_SEC for a, b in zip(tail, tail[1:])):
        return built
    return c5_rows


def analyse(master: MasterSignalEngine, asset: str, c1_rows, c5_rows, payout: Optional[float] = None,
            now: Optional[datetime] = None) -> Decision:
    d = Decision()
    now = now or datetime.now(timezone.utc)
    if payout is not None and payout < config.MIN_PAYOUT:
        d.reject = f"payout {payout}% below minimum"
        return d
    c1, c5 = to_candles(c1_rows), to_candles(c5_rows)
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
    engines = sig["engine_confirmations"]
    d.strong_solo = bool(sig.get("strong_solo"))
    if "breakout" in engines and "trend" not in engines and "breakout" not in sig.get("strong_solo", []):   # weak breakouts without trend support lost most in live results
        d.reject = "breakout without trend confirmation"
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
    return master.revalidate_at_entry(d.signal, to_candles(c1_rows), to_candles(c5_rows), now)


def new_master() -> MasterSignalEngine:
    """Two concepts only: trend with momentum, and trend reversal. Each can signal on its own."""
    m = _new_master_all()
    m.cfg.engine_weights = {"trend": 1.0, "reversal": 1.0}
    m.cfg.required_any_of = ("trend", "reversal")
    m.cfg.min_confirmations = 1
    full = m._run_engines
    m._run_engines = lambda c1, now: {k: v for k, v in full(c1, now).items() if k in ("trend", "reversal")}
    return m
