"""Chronological, look-ahead-free signal simulation with realistic timing."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from engines.common import Candle

from .data import Dataset
from .metrics import CANCELLED, UNVERIFIED, classify

SESSIONS = (("asia", 0, 7), ("london", 7, 13), ("new_york", 13, 21), ("late", 21, 24))   # UTC hours


@dataclass
class SimConfig:
    expiry_s: int = 120
    tf_s: int = 60
    compute_delay_s: int = 2      # engine runs this long after the candle closes
    notify_delay_s: int = 10      # time until the user actually receives the signal
    revalidate_delay_s: int = 1   # entry-time check happens just after the planned entry boundary
    advance_notice_s: int = 60
    history_1m: int = 150
    history_5m: int = 60
    warmup: int = 40
    step: int = 1


@dataclass
class Trade:
    engine: str
    asset: str
    decision: str
    signal_time: datetime
    entry_time: datetime
    expiry_time: datetime
    status: str
    entry_price: Optional[float] = None
    expiry_price: Optional[float] = None
    reason: str = ""
    score: float = 0.0
    session: str = ""
    condition: str = ""
    payout: Optional[float] = None
    data_kind: str = ""

    def row(self) -> Dict[str, Any]:
        d = dict(self.__dict__)
        for k in ("signal_time", "entry_time", "expiry_time"):
            d[k] = d[k].isoformat()
        return d


def session_of(t: datetime) -> str:
    h = t.astimezone(timezone.utc).hour
    return next(n for n, a, b in SESSIONS if a <= h < b)


def condition_of(c1: List[Candle], n: int = 20) -> str:
    """Label from raw closes only: net move / total path over the last n candles."""
    w = c1[-n:]
    if len(w) < n:
        return "unknown"
    path = sum(abs(b.close - a.close) for a, b in zip(w, w[1:]))
    if path == 0:
        return "flat"
    net = w[-1].close - w[0].close
    if abs(net) / path < 0.12:
        return "sideways"
    return "uptrend" if net > 0 else "downtrend"


def aggregate_5m(c1: List[Candle]) -> List[Candle]:
    buckets: Dict[int, List[Candle]] = {}
    for c in c1:
        buckets.setdefault(int(c.ts.timestamp()) // 300, []).append(c)
    out = []
    for b in sorted(buckets):
        g = buckets[b]
        if len(g) == 5 and all(int(x.ts.timestamp()) == b * 300 + 60 * i for i, x in enumerate(g)):
            out.append(Candle(g[0].ts, g[0].open, max(x.high for x in g), min(x.low for x in g), g[-1].close))
    return out


class Simulator:
    def __init__(self, dataset: Dataset, adapter, cfg: Optional[SimConfig] = None):
        self.ds, self.adapter, self.cfg = dataset, adapter, cfg or SimConfig()
        self.c1 = dataset.candles
        self.ts1 = [c.ts for c in self.c1]
        self.by_ts = {c.ts: c for c in self.c1}
        self.c5 = aggregate_5m(self.c1)
        self.end5 = [c.ts + timedelta(seconds=300) for c in self.c5]

    def visible(self, now: datetime):
        """Only candles whose interval has fully closed at `now`. The single place data is exposed."""
        cfg = self.cfg
        j = bisect_right(self.ts1, now - timedelta(seconds=cfg.tf_s))
        k = bisect_right(self.end5, now)
        return self.c1[max(0, j - cfg.history_1m):j], self.c5[max(0, k - cfg.history_5m):k]

    def run(self, t_from: Optional[datetime] = None, t_to: Optional[datetime] = None) -> List[Trade]:
        cfg, ds = self.cfg, self.ds
        margin = timedelta(seconds=cfg.advance_notice_s + cfg.tf_s + cfg.expiry_s + 10)
        t_from = t_from or self.c1[0].ts
        t_to = t_to or (self.c1[-1].ts + timedelta(seconds=cfg.tf_s))
        trades: List[Trade] = []
        for i in range(cfg.warmup, len(self.c1), cfg.step):
            now = self.c1[i].ts + timedelta(seconds=cfg.tf_s + cfg.compute_delay_s)
            if now < t_from:
                continue
            if now + margin > t_to:
                break
            v1, v5 = self.visible(now)
            sig = self.adapter.generate(ds.meta.asset, v1, v5, now)
            if sig is None:
                continue
            planned: datetime = sig["planned_entry"]
            tr = Trade(self.adapter.name, ds.meta.asset, sig["decision"], now, planned,
                       planned + timedelta(seconds=cfg.expiry_s), "", score=float(sig.get("score") or 0.0),
                       session=session_of(planned), condition=condition_of(v1), payout=ds.meta.payout,
                       data_kind=ds.meta.data_kind)
            if now + timedelta(seconds=cfg.notify_delay_s) > planned:
                tr.status, tr.reason = CANCELLED, "notification arrived after planned entry"
            else:
                rev_now = planned + timedelta(seconds=cfg.revalidate_delay_s)
                r1, r5 = self.visible(rev_now)
                why = self.adapter.revalidate(sig, r1, r5, rev_now)
                if why:
                    tr.status, tr.reason = CANCELLED, why
                else:
                    e = self.by_ts.get(planned)
                    x = self.by_ts.get(planned + timedelta(seconds=cfg.expiry_s - cfg.tf_s))
                    if e is None or x is None:
                        tr.status, tr.reason = UNVERIFIED, "entry or expiry candle missing in data"
                    else:
                        tr.entry_price, tr.expiry_price = e.open, x.close
                        tr.status = classify(sig["decision"], e.open, x.close)
            trades.append(tr)
        trades.sort(key=lambda t: t.entry_time)
        return trades
