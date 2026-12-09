"""Engine V2: weighted multi-factor analysis (structure, SMC, momentum, Bollinger, MTF). Pure pandas.
Closed candles only. Returns a V2Result; never forces a direction. Confidence is an internal score, not a win probability."""
import os
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
import pandas as pd

from . import indicators as ind

W = {"htf": 20, "structure": 20, "smc": 20, "ema": 10, "momentum": 15, "bb_sr": 10, "adx": 5}  # sums to 100
MIN_SCORE = int(os.getenv("V2_MIN_SCORE", "65"))
MIN_GAP = int(os.getenv("V2_MIN_GAP", "30"))
ADX_MIN = int(os.getenv("ADX_MIN", "20"))


@dataclass
class V2Result:
    direction: str = "WAIT"
    bull: float = 0.0
    bear: float = 0.0
    reject: Optional[str] = None
    reasons: List[str] = field(default_factory=list)


def _df(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    return df if df.empty else df.sort_values("t").drop_duplicates("t").reset_index(drop=True)


def stochastic(df, k=14, d=3, slow=3):
    lo, hi = df["l"].rolling(k).min(), df["h"].rolling(k).max()
    raw = 100 * (df["c"] - lo) / (hi - lo).replace(0, np.nan)
    kk = raw.rolling(slow).mean()
    return kk.fillna(50), kk.rolling(d).mean().fillna(50)


def bollinger(c, n=20, sd=2.0):
    m = c.rolling(n).mean()
    s = c.rolling(n).std()
    return m, m + sd * s, m - sd * s


def swings(df, n=2):
    """Fractal swing highs/lows; a swing is confirmed only n candles later (no look-ahead)."""
    hs, ls = [], []
    for i in range(n, len(df) - n):
        if df["h"].iloc[i] == df["h"].iloc[i - n:i + n + 1].max():
            hs.append((i, float(df["h"].iloc[i])))
        if df["l"].iloc[i] == df["l"].iloc[i - n:i + n + 1].min():
            ls.append((i, float(df["l"].iloc[i])))
    return hs, ls


def structure(df):
    """+1 HH/HL, -1 LH/LL, 0 mixed; plus BOS flag (+1/-1/0) on last close."""
    hs, ls = swings(df)
    if len(hs) < 2 or len(ls) < 2:
        return 0, 0
    hh, hl = hs[-1][1] > hs[-2][1], ls[-1][1] > ls[-2][1]
    lh, ll = hs[-1][1] < hs[-2][1], ls[-1][1] < ls[-2][1]
    t = 1 if hh and hl else -1 if lh and ll else 0
    last = float(df["c"].iloc[-1])
    bos = 1 if last > hs[-1][1] else -1 if last < ls[-1][1] else 0
    return t, bos


def sweep(df, look=20):
    """+1 = sell-side liquidity swept and rejected (bullish), -1 = buy-side swept and rejected (bearish)."""
    last = df.iloc[-1]
    prior = df.iloc[-look - 1:-1]
    rng, body, up, lo = ind.candle_parts(last)
    if last.l < prior["l"].min() and last.c > prior["l"].min() and lo / rng >= 0.5:
        return 1
    if last.h > prior["h"].max() and last.c < prior["h"].max() and up / rng >= 0.5:
        return -1
    return 0


def fvg(df, look=12):
    """+1 if price sits inside an unmitigated bullish FVG, -1 for bearish."""
    d = df.iloc[-look:].reset_index(drop=True)
    px = float(d["c"].iloc[-1])
    for i in range(len(d) - 3, 1, -1):
        if d["l"].iloc[i] > d["h"].iloc[i - 2]:
            lo_, hi_ = d["h"].iloc[i - 2], d["l"].iloc[i]
            if lo_ <= px <= hi_ and d["l"].iloc[i + 1:].min() > lo_:
                return 1
        if d["h"].iloc[i] < d["l"].iloc[i - 2]:
            lo_, hi_ = d["h"].iloc[i], d["l"].iloc[i - 2]
            if lo_ <= px <= hi_ and d["h"].iloc[i + 1:].max() < hi_:
                return -1
    return 0


def _trend(df):
    if len(df) < 55:
        return 0
    c = df["c"]
    e21, e50 = ind.ema(c, 21), ind.ema(c, 50)
    if e21.iloc[-1] > e50.iloc[-1] and c.iloc[-1] > e21.iloc[-1]:
        return 1
    if e21.iloc[-1] < e50.iloc[-1] and c.iloc[-1] < e21.iloc[-1]:
        return -1
    return 0


def analyse_v2(c1, c5, c15) -> V2Result:
    r = V2Result()
    d1, d5, d15 = _df(c1), _df(c5), _df(c15)
    if len(d1) < 80 or len(d5) < 55 or len(d15) < 55:
        r.reject = "insufficient data"
        return r
    t5, t15 = _trend(d5), _trend(d15)
    if t5 and t15 and t5 != t15:
        r.reject = "5M/15M conflict"
        return r
    c = d1["c"]
    ax, pdi, mdi = ind.adx(d1)
    a = ind.atr(d1)
    if ax.iloc[-1] < ADX_MIN:
        r.reject = "ranging (ADX low)"
        return r
    if a.iloc[-1] > 2.5 * a.iloc[-50:].mean():
        r.reject = "extreme volatility"
        return r
    last = d1.iloc[-1]
    rng, body, up, lo = ind.candle_parts(last)
    if body / rng < 0.2:
        r.reject = "indecision candle"
        return r

    e9, e21, e50 = ind.ema(c, 9), ind.ema(c, 21), ind.ema(c, 50)
    rs = ind.rsi(c)
    _, _, mh = ind.macd(c)
    k, dd = stochastic(d1)
    mid, ub, lb = bollinger(c)
    s5, bos5 = structure(d5)
    sw, fv = sweep(d1), fvg(d1)

    def score(sg):
        s, why = 0.0, []
        if (t5 == sg) + (t15 == sg) == 2:
            s += W["htf"]; why.append("HTF 5M+15M")
        elif (t5 == sg) or (t15 == sg):
            s += W["htf"] * 0.4
        if s5 == sg:
            s += W["structure"] * (1.0 if bos5 == sg else 0.6); why.append("structure" + ("+BOS" if bos5 == sg else ""))
        if sw == sg:
            s += W["smc"] * 0.6; why.append("liq sweep")
        if fv == sg:
            s += W["smc"] * 0.4; why.append("FVG")
        if (e9.iloc[-1] - e21.iloc[-1]) * sg > 0 and (e21.iloc[-1] - e50.iloc[-1]) * sg > 0 and (c.iloc[-1] - e21.iloc[-1]) * sg > 0:
            s += W["ema"]; why.append("EMA")
        # RSI/MACD/Stoch are correlated: one combined factor, not three
        m = 0
        m += (rs.iloc[-1] - 50) * sg > 0 and (rs.iloc[-1] - rs.iloc[-2]) * sg > 0 and 30 < rs.iloc[-1] < 70
        m += mh.iloc[-1] * sg > 0 and (mh.iloc[-1] - mh.iloc[-2]) * sg >= 0
        m += (k.iloc[-1] - dd.iloc[-1]) * sg > 0 and (k.iloc[-1] < 80 if sg == 1 else k.iloc[-1] > 20)
        if m >= 2:
            s += W["momentum"] * (m / 3); why.append(f"momentum{m}/3")
        stretched = (c.iloc[-1] > ub.iloc[-1]) if sg == 1 else (c.iloc[-1] < lb.iloc[-1])
        if (c.iloc[-1] - mid.iloc[-1]) * sg > 0 and not stretched:
            s += W["bb_sr"]; why.append("BB room")
        if ax.iloc[-1] >= ADX_MIN and (pdi.iloc[-1] - mdi.iloc[-1]) * sg > 0:
            s += W["adx"]; why.append("ADX")
        return s, why

    r.bull, bw = score(1)
    r.bear, sw_ = score(-1)
    sg = 1 if r.bull > r.bear else -1
    top, other = (r.bull, r.bear) if sg == 1 else (r.bear, r.bull)
    r.reasons = bw if sg == 1 else sw_
    if (t5 == -sg) or (t15 == -sg):
        r.reject = "higher timeframe opposes"
    elif top < MIN_SCORE:
        r.reject = f"score {top:.0f} < {MIN_SCORE}"
    elif top - other < MIN_GAP:
        r.reject = "conflicting evidence"
    else:
        r.direction = "CALL" if sg == 1 else "PUT"
    return r
