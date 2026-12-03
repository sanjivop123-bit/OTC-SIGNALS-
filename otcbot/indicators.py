"""Indicators on pandas DataFrames with columns o,h,l,c. Input must be CLOSED candles only."""
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(c: pd.Series, n: int = 14) -> pd.Series:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out[(dn == 0) & (up > 0)] = 100.0
    return out.fillna(50.0)


def macd(c: pd.Series, fast=12, slow=26, sig=9):
    line = ema(c, fast) - ema(c, slow)
    signal = ema(line, sig)
    return line, signal, line - signal


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - pc).abs(), (df["l"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int = 14):
    up = df["h"].diff()
    dn = -df["l"].diff()
    plus = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    a = atr(df, n).replace(0, np.nan)
    pdi = 100 * plus.ewm(alpha=1 / n, adjust=False).mean() / a
    mdi = 100 * minus.ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean().fillna(0), pdi.fillna(0), mdi.fillna(0)


def candle_parts(r):
    rng = max(r.h - r.l, 1e-12)
    body = abs(r.c - r.o)
    upper = r.h - max(r.o, r.c)
    lower = min(r.o, r.c) - r.l
    return rng, body, upper, lower


def bullish_engulfing(p, r) -> bool:
    return p.c < p.o and r.c > r.o and r.o <= p.c and r.c >= p.o


def bearish_engulfing(p, r) -> bool:
    return p.c > p.o and r.c < r.o and r.o >= p.c and r.c <= p.o


def bullish_pin(r) -> bool:
    rng, body, up, lo = candle_parts(r)
    return lo >= 2 * max(body, rng * 0.05) and lo / rng >= 0.6 and (r.c - r.l) / rng >= 0.66


def bearish_pin(r) -> bool:
    rng, body, up, lo = candle_parts(r)
    return up >= 2 * max(body, rng * 0.05) and up / rng >= 0.6 and (r.h - r.c) / rng >= 0.66
