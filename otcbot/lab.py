"""Indicator lab: every Quotex-style indicator reduces to a +1/-1/0 vote on the last closed 1M candle.
Used only to MEASURE each indicator's real 2-minute accuracy on the live feed (no signals are sent from here).
Volume Oscillator / Weis Waves are skipped: the feed has no volume."""
import numpy as np
import pandas as pd
from . import indicators as ind


def _sg(x):
    try:
        x = float(x)
    except Exception:
        return 0
    return 1 if x > 0 else -1 if x < 0 else 0


def _rev(x, lo, hi):
    """oversold -> +1 (expect up), overbought -> -1."""
    try:
        x = float(x)
    except Exception:
        return 0
    return 1 if x < lo else -1 if x > hi else 0


def _smma(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()


def supertrend(df, n=10, m=3.0):
    a = ind.atr(df, n).values
    hl2 = ((df["h"] + df["l"]) / 2).values
    ub, lb, c = hl2 + m * a, hl2 - m * a, df["c"].values
    fu, fl, d = ub.copy(), lb.copy(), 1
    for i in range(1, len(c)):
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        if d == 1 and c[i] < fl[i]:
            d = -1
        elif d == -1 and c[i] > fu[i]:
            d = 1
    return d


def psar(df, step=0.02, mx=0.2):
    h, l = df["h"].values, df["l"].values
    bull, sar, ep, af = True, l[0], h[0], step
    for i in range(1, len(h)):
        sar = sar + af * (ep - sar)
        if bull:
            sar = min(sar, l[i - 1], l[i - 2] if i > 1 else l[i - 1])
            if l[i] < sar:
                bull, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, mx)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i > 1 else h[i - 1])
            if h[i] > sar:
                bull, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, mx)
    return 1 if bull else -1


def votes(df):
    c, h, l = df["c"], df["h"], df["l"]
    v = {}

    def put(name, fn):
        try:
            v[name] = int(fn())
        except Exception:
            v[name] = 0

    r = ind.rsi(c)
    put("rsi_trend", lambda: 1 if r.iloc[-1] > 50 and r.iloc[-1] > r.iloc[-2] else -1 if r.iloc[-1] < 50 and r.iloc[-1] < r.iloc[-2] else 0)
    put("rsi_rev", lambda: _rev(r.iloc[-1], 30, 70))
    _, _, mh = ind.macd(c)
    put("macd_hist", lambda: _sg(mh.iloc[-1]))
    put("macd_accel", lambda: _sg(mh.iloc[-1] - mh.iloc[-2]))
    lo14, hi14 = l.rolling(14).min(), h.rolling(14).max()
    k = (100 * (c - lo14) / (hi14 - lo14).replace(0, np.nan)).rolling(3).mean()
    d3 = k.rolling(3).mean()
    put("stoch_trend", lambda: _sg(k.iloc[-1] - d3.iloc[-1]))
    put("stoch_rev", lambda: _rev(k.iloc[-1], 20, 80))
    tp = (h + l + c) / 3
    w = tp.iloc[-20:]
    cci = (tp.iloc[-1] - w.mean()) / (0.015 * np.abs(w - w.mean()).mean())
    put("cci_trend", lambda: _sg(cci))
    put("cci_rev", lambda: _rev(cci, -100, 100))
    wr = -100 * (hi14 - c) / (hi14 - lo14).replace(0, np.nan)
    put("williams_rev", lambda: _rev(wr.iloc[-1], -80, -20))
    put("momentum", lambda: _sg(c.iloc[-1] - c.iloc[-11]))
    put("roc", lambda: _sg(c.iloc[-1] / c.iloc[-13] - 1))

    def aroon():
        wh, wl = h.iloc[-14:].values, l.iloc[-14:].values
        up = 100 * (13 - (13 - int(np.where(wh == wh.max())[0][-1]))) / 13
        dn = 100 * (13 - (13 - int(np.where(wl == wl.min())[0][-1]))) / 13
        return _sg(up - dn)
    put("aroon", aroon)
    med = (h + l) / 2
    put("awesome", lambda: _sg(med.rolling(5).mean().iloc[-1] - med.rolling(34).mean().iloc[-1]))
    e13 = ind.ema(c, 13)
    put("bulls_bears", lambda: _sg((h.iloc[-1] - e13.iloc[-1]) + (l.iloc[-1] - e13.iloc[-1])))
    dmax = (h - h.shift()).clip(lower=0).rolling(14).mean()
    dmin = (l.shift() - l).clip(lower=0).rolling(14).mean()
    dem = dmax / (dmax + dmin)
    put("demarker_rev", lambda: _rev(dem.iloc[-1], 0.3, 0.7))
    put("demarker_trend", lambda: _sg(dem.iloc[-1] - 0.5))

    def stc():
        m = ind.ema(c, 23) - ind.ema(c, 50)
        s1 = 100 * (m - m.rolling(10).min()) / (m.rolling(10).max() - m.rolling(10).min()).replace(0, np.nan)
        s1 = s1.ewm(alpha=0.5, adjust=False).mean()
        s2 = 100 * (s1 - s1.rolling(10).min()) / (s1.rolling(10).max() - s1.rolling(10).min()).replace(0, np.nan)
        s2 = s2.ewm(alpha=0.5, adjust=False).mean()
        return _sg(s2.iloc[-1] - s2.iloc[-2])
    put("schaff", stc)

    def vortex():
        tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1).rolling(14).sum()
        vp = (h - l.shift()).abs().rolling(14).sum() / tr
        vm = (l - h.shift()).abs().rolling(14).sum() / tr
        return _sg(vp.iloc[-1] - vm.iloc[-1])
    put("vortex", vortex)

    def alligator():
        jaw, teeth, lips = _smma(med, 13).shift(8), _smma(med, 8).shift(5), _smma(med, 5).shift(3)
        if lips.iloc[-1] > teeth.iloc[-1] > jaw.iloc[-1]:
            return 1
        if lips.iloc[-1] < teeth.iloc[-1] < jaw.iloc[-1]:
            return -1
        return 0
    put("alligator", alligator)
    m20, s20 = c.rolling(20).mean(), c.rolling(20).std()
    put("bb_trend", lambda: _sg(c.iloc[-1] - m20.iloc[-1]))
    put("bb_rev", lambda: 1 if c.iloc[-1] < m20.iloc[-1] - 2 * s20.iloc[-1] else -1 if c.iloc[-1] > m20.iloc[-1] + 2 * s20.iloc[-1] else 0)
    e20, a14 = ind.ema(c, 20), ind.atr(df)
    put("keltner_rev", lambda: 1 if c.iloc[-1] < e20.iloc[-1] - 2 * a14.iloc[-1] else -1 if c.iloc[-1] > e20.iloc[-1] + 2 * a14.iloc[-1] else 0)
    put("envelope_rev", lambda: 1 if c.iloc[-1] < m20.iloc[-1] * 0.9995 else -1 if c.iloc[-1] > m20.iloc[-1] * 1.0005 else 0)
    put("donchian", lambda: 1 if c.iloc[-1] > h.shift().rolling(20).max().iloc[-1] else -1 if c.iloc[-1] < l.shift().rolling(20).min().iloc[-1] else 0)

    def ichi():
        ten = (h.rolling(9).max() + l.rolling(9).min()) / 2
        kij = (h.rolling(26).max() + l.rolling(26).min()) / 2
        sa = ((ten + kij) / 2).shift(26)
        sb = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
        top, bot = max(sa.iloc[-1], sb.iloc[-1]), min(sa.iloc[-1], sb.iloc[-1])
        return 1 if c.iloc[-1] > top else -1 if c.iloc[-1] < bot else 0
    put("ichimoku", ichi)
    put("supertrend", lambda: supertrend(df))
    put("ma_cross", lambda: _sg(ind.ema(c, 9).iloc[-1] - ind.ema(c, 21).iloc[-1]))
    put("psar", lambda: psar(df))
    put("adx_di", lambda: _sg(ind.adx(df)[1].iloc[-1] - ind.adx(df)[2].iloc[-1]))
    try:
        v.update(pattern_votes(df))
    except Exception:
        pass
    return v


def pattern_votes(df):
    o, h, l, c = df["o"], df["h"], df["l"], df["c"]
    col = np.sign((c - o).values)
    v = {}
    for n in (2, 3, 4, 5):
        w = col[-n:]
        s = 1 if (w > 0).all() else -1 if (w < 0).all() else 0
        v[f"streak{n}_rev"], v[f"streak{n}_cont"] = -s, s
    body = (c - o).abs()
    big = body.iloc[-1] > 2 * body.iloc[-21:-1].mean()
    d = int(col[-1])
    v["bigbody_rev"], v["bigbody_cont"] = (-d if big else 0), (d if big else 0)
    rng = (h - l).replace(0, np.nan)
    uw = (h - np.maximum(o, c)) / rng
    lw = (np.minimum(o, c) - l) / rng
    v["pin"] = 1 if lw.iloc[-1] >= 0.6 else -1 if uw.iloc[-1] >= 0.6 else 0
    po, pc, lo_, lc = o.iloc[-2], c.iloc[-2], o.iloc[-1], c.iloc[-1]
    v["engulf"] = 1 if (pc < po and lc > lo_ and lo_ <= pc and lc >= po) else -1 if (pc > po and lc < lo_ and lo_ >= pc and lc <= po) else 0
    v["alt3"] = int(-col[-1]) if (col[-1] != col[-2] and col[-2] != col[-3] and col[-1] != 0 and col[-2] != 0 and col[-3] != 0) else 0
    v["last_cont"], v["last_rev"] = d, -d
    return {k: int(x) for k, x in v.items()}


def setup_votes(d1, d5):
    """Structure-based setups. tr = 5M trend, only when EMA trend and HH/HL (LH/LL) structure agree."""
    from .analysis import structure, _trend, swings
    t5 = _trend(d5)
    s5, _ = structure(d5)
    tr = t5 if (t5 == s5 and t5 != 0) else 0
    o, h, l, c = d1["o"], d1["h"], d1["l"], d1["c"]
    col = np.sign((c - o).values)
    body = (c - o).abs()
    avg = body.iloc[-21:-1].mean()
    rng = (h - l).replace(0, np.nan)
    lw = float((min(o.iloc[-1], c.iloc[-1]) - l.iloc[-1]) / rng.iloc[-1])
    uw = float((h.iloc[-1] - max(o.iloc[-1], c.iloc[-1])) / rng.iloc[-1])
    atr = float(ind.atr(d1).iloc[-1])
    v = {}

    def pb(sg):
        w = col[-8:-1]
        return bool(tr == sg and (w == -sg).sum() >= 2 and col[-1] == sg and body.iloc[-1] >= 1.2 * avg
                    and (c.iloc[-1] > h.iloc[-2] if sg == 1 else c.iloc[-1] < l.iloc[-2]))
    v["tm_pullback"] = 1 if pb(1) else -1 if pb(-1) else 0
    hi20, lo20 = h.iloc[-21:-1].max(), l.iloc[-21:-1].min()
    big = body.iloc[-1] >= 1.5 * avg
    v["tm_breakout"] = 1 if (tr == 1 and c.iloc[-1] > hi20 and big) else -1 if (tr == -1 and c.iloc[-1] < lo20 and big) else 0
    b = body.iloc[-3:].values
    v["tm_momentum"] = int(tr) if (tr != 0 and (col[-3:] == tr).all() and b[0] < b[1] < b[2]) else 0
    sw = 1 if (l.iloc[-1] < lo20 and c.iloc[-1] > lo20 and lw >= 0.5) else -1 if (h.iloc[-1] > hi20 and c.iloc[-1] < hi20 and uw >= 0.5) else 0
    v["rv_sweep"] = sw
    v["rv_sweep_wt"] = sw if (sw != 0 and sw == tr) else 0
    v["rv_sweep_ct"] = sw if (sw != 0 and tr != 0 and sw == -tr) else 0
    w4 = col[-5:-1]
    engb = bool(c.iloc[-2] < o.iloc[-2] and c.iloc[-1] > o.iloc[-1] and o.iloc[-1] <= c.iloc[-2] and c.iloc[-1] >= o.iloc[-2])
    engs = bool(c.iloc[-2] > o.iloc[-2] and c.iloc[-1] < o.iloc[-1] and o.iloc[-1] >= c.iloc[-2] and c.iloc[-1] <= o.iloc[-2])
    v["rv_exhaust"] = 1 if ((w4 == -1).all() and (engb or (col[-1] == 1 and lw >= 0.5))) else -1 if ((w4 == 1).all() and (engs or (col[-1] == -1 and uw >= 0.5))) else 0
    hs, ls = swings(d1.iloc[-80:].reset_index(drop=True))
    hp, lp = [x[1] for x in hs], [x[1] for x in ls]

    def zone(levels, px):
        return any(abs(px - lv) <= 0.3 * atr and sum(abs(x - lv) <= 0.3 * atr for x in levels) >= 2 for lv in levels)
    v["rv_sr"] = -1 if (zone(hp, h.iloc[-1]) and uw >= 0.5) else 1 if (zone(lp, l.iloc[-1]) and lw >= 0.5) else 0
    return {k: int(x) for k, x in v.items()}
