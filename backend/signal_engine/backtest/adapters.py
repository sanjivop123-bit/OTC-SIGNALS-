"""Uniform adapters over the four engines and the Master engine."""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

from engines import breakout_engine, reversal_engine, time_movement_engine, trend_engine
from engines.common import CALL, PUT, Candle, validate_candles
from master_signal_engine import MasterConfig, MasterSignalEngine, STATUS_CONFIRMED, STATUS_PENDING

ENGINES = {"trend": trend_engine, "breakout": breakout_engine, "reversal": reversal_engine,
           "time": time_movement_engine}
DISPLAY = {"trend": "Trend with Momentum", "breakout": "Breakout", "reversal": "Reversal",
           "time": "Time with Movement", "master": "Master Signal Engine"}


def planned_entry(now: datetime, advance_s: int = 60, tf_s: int = 60) -> datetime:
    t = now.timestamp() + advance_s
    return datetime.fromtimestamp(-(-t // tf_s) * tf_s, tz=timezone.utc)


class MasterAdapter:
    name = "master"

    def __init__(self, **cfg):
        self.engine = MasterSignalEngine(MasterConfig(**cfg))

    def generate(self, asset: str, c1: Sequence[Candle], c5: Sequence[Candle], now: datetime) -> Optional[Dict[str, Any]]:
        sig = self.engine.generate_signal(asset, c1, c5, now)
        if sig["status"] != STATUS_PENDING:
            return None
        return {"decision": sig["decision"], "planned_entry": datetime.fromisoformat(sig["planned_entry_time"]),
                "score": sig["score"], "engines": list(sig["engine_confirmations"]), "raw": sig}

    def revalidate(self, sig, c1, c5, now) -> Optional[str]:
        out = self.engine.revalidate_at_entry(sig["raw"], c1, c5, now)
        return None if out["status"] == STATUS_CONFIRMED else "; ".join(out.get("cancel_reasons", ["cancelled"]))


class SingleEngineAdapter:
    def __init__(self, key: str, min_strength: float = 55.0, dedupe_s: int = 300, advance_s: int = 60,
                 max_age_s: float = 20.0, min_candles: int = 30):
        self.name, self.mod = key, ENGINES[key]
        self.min_strength, self.dedupe_s, self.advance_s = min_strength, dedupe_s, advance_s
        self.max_age_s, self.min_candles = max_age_s, min_candles
        self._last: Dict[tuple, datetime] = {}

    def _decide(self, c1, now):
        usable, issues = validate_candles(c1, 60, now, self.max_age_s, self.min_candles)
        if issues:
            return None, None
        r = self.mod.analyze(usable, None, now)
        if r.decision in (CALL, PUT) and r.strength >= self.min_strength:
            return r.decision, r.strength
        return None, None

    def generate(self, asset, c1, c5, now):
        d, s = self._decide(c1, now)
        if d is None:
            return None
        last = self._last.get((asset, d))
        if last is not None and (now - last).total_seconds() < self.dedupe_s:
            return None
        self._last[(asset, d)] = now
        return {"decision": d, "planned_entry": planned_entry(now, self.advance_s), "score": s,
                "engines": [self.name], "raw": None}

    def revalidate(self, sig, c1, c5, now) -> Optional[str]:
        d, _ = self._decide(c1, now)
        return None if d == sig["decision"] else f"setup changed at entry (now {d or 'NO TRADE'})"


def make_adapter(name: str, **params):
    return MasterAdapter(**params) if name == "master" else SingleEngineAdapter(name, **params)
