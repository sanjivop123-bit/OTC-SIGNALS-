"""Multi-timeframe confirmation scoring. Returns CALL / PUT / WAIT. Never forces a direction.
1M = entry analysis, 5M = trend, 15M = higher-timeframe. Expiry is always 2 minutes (config.EXPIRY_SEC)."""
from dataclasses import dataclass, field
from typing import List, Optional
import pandas as pd
from . import indicators as ind
from . import config


@dataclass
class Decision:
    direction: str = "WAIT"          # CALL | PUT | WAIT
    score: int = 0
    max_score: int = 6
    passed: List[str] = field(default_factory=list)
    reject: Optional[str] = None
    trend5: str = "Neutral"
    trend15: str = "Neutral"
    adx: float = 0.0
    rsi: float = 0.0
    atr: float = 0.0
    candle_t: int = 0


def to_df(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values("t").drop_duplicates("t").reset_index(drop=True)


def htf_trend(df: pd.DataFrame) -> int:
    """+1 bullish, -1 bearish, 0 neutral. Uses closed candles only."""
    if len(df) < 55:
        return 0
    c = df["c"]
    e21, e50 = ind.ema(c, 21), ind.ema(c, 50)
    if e21.iloc[-1] > e50.iloc[-1] and c.iloc[-1] > e21.iloc[-1]:
        return 1
    if e21.iloc[-1] < e50.iloc[-1] and c.iloc[-1] < e21.iloc[-1]:
        return -1
    return 0


NAME = {1: "Bullish", -1: "Bearish", 0: "Neutral"}


def analyse(c1, c5, c15, payout: Optional[float] = None, min_score: Optional[int] = None) -> Decision:
    min_score = min_score or config.MIN_SCORE
    d = Decision()
    df = to_df(c1)
    if len(df) < 80:
        d.reject = "insufficient 1M data"
        return d
    d.candle_t = int(df["t"].iloc[-1])
    t5, t15 = htf_trend(to_df(c5)), htf_trend(to_df(c15))
    d.trend5, d.trend15 = NAME[t5], NAME[t15]
    if payout is not None and payout < config.MIN_PAYOUT:
        d.reject = f"payout {payout}% below minimum"
        return d
    if t5 and t15 and t5 != t15:
        d.reject = "5M and 15M conflict"
        return d

    c = df["c"]
    e9, e21, e50 = ind.ema(c, 9), ind.ema(c, 21), ind.ema(c, 50)
    r = ind.rsi(c)
    m, ms, mh = ind.macd(c)
    a = ind.atr(df)
    ax, pdi, mdi = ind.adx(df)
    last, prev = df.iloc[-1], df.iloc[-2]
    d.adx, d.rsi, d.atr = float(ax.iloc[-1]), float(r.iloc[-1]), float(a.iloc[-1])

    if d.adx < config.ADX_MIN:
        d.reject = "sideways market (ADX low)"
        return d
    if a.iloc[-1] > 2.5 * a.iloc[-50:].mean():
        d.reject = "extreme volatility"
        return d
    rng, body, up, lo = ind.candle_parts(last)
    if body / rng < 0.2:
        d.reject = "indecision candle"
        return d

    res = df["h"].iloc[-31:-1].max()
    sup = df["l"].iloc[-31:-1].min()

    def side(sign: int):
        s, p = 0, []
        up_ = sign == 1
        if (e9.iloc[-1] > e21.iloc[-1] > e50.iloc[-1] and c.iloc[-1] > e21.iloc[-1]) if up_ else \
           (e9.iloc[-1] < e21.iloc[-1] < e50.iloc[-1] and c.iloc[-1] < e21.iloc[-1]):
            s += 1; p.append("EMA")
        if (50 <= r.iloc[-1] <= 68 and r.iloc[-1] > r.iloc[-2]) if up_ else \
           (32 <= r.iloc[-1] <= 50 and r.iloc[-1] < r.iloc[-2]):
            s += 1; p.append("RSI")
        if (m.iloc[-1] > ms.iloc[-1] and mh.iloc[-1] > 0 and mh.iloc[-1] >= mh.iloc[-2]) if up_ else \
           (m.iloc[-1] < ms.iloc[-1] and mh.iloc[-1] < 0 and mh.iloc[-1] <= mh.iloc[-2]):
            s += 1; p.append("MACD")
        if ax.iloc[-1] >= config.ADX_MIN and ((pdi.iloc[-1] > mdi.iloc[-1]) if up_ else (pdi.iloc[-1] < mdi.iloc[-1])):
            s += 1; p.append("ADX")
        pat = (ind.bullish_engulfing(prev, last) or ind.bullish_pin(last)) if up_ else \
              (ind.bearish_engulfing(prev, last) or ind.bearish_pin(last))
        mom = (last.c > last.o and body / rng >= 0.55 and last.c > prev.h) if up_ else \
              (last.c < last.o and body / rng >= 0.55 and last.c < prev.l)
        if pat or mom:
            s += 1; p.append("Candle")
        if (t5 == sign and t15 == sign):
            s += 1; p.append("MTF")
        return s, p

    sc, pc = side(1)
    sp, pp = side(-1)
    if sc == sp:
        d.reject = "conflicting indicators"
        return d
    sign = 1 if sc > sp else -1
    score, passed = (sc, pc) if sign == 1 else (sp, pp)
    d.score, d.passed = score, passed
    if (t5 == -sign) or (t15 == -sign):
        d.reject = "higher timeframe opposes"
        return d
    if score < min_score:
        d.reject = f"score {score}/6 below minimum {min_score}"
        return d
    # false-breakout / rejection-wick / S&R proximity filters
    if sign == 1 and (res - last.c) < 0.3 * a.iloc[-1] and last.h <= res:
        d.reject = "price pressed against resistance"
        return d
    if sign == -1 and (last.c - sup) < 0.3 * a.iloc[-1] and last.l >= sup:
        d.reject = "price pressed against support"
        return d
    if (sign == 1 and up / rng >= 0.5 and last.h > res) or (sign == -1 and lo / rng >= 0.5 and last.l < sup):
        d.reject = "false breakout"
        return d
    d.direction = "CALL" if sign == 1 else "PUT"
    return d
