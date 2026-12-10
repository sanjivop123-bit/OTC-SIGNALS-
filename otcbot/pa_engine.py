"""Price Action engines. NO traditional indicators (no RSI/MACD/EMA/SMA/BB/Stoch/ADX/ATR): raw OHLC, swings and candle geometry only.
Four independent engines (trend+momentum, breakout, reversal, time-with-movement) + a master decision.
Runs in measurement (shadow) mode: results are tallied by the lab, nothing is sent to users. Scores are internal, not win probabilities."""
import os

import numpy as np

MIN_SCORE = int(os.getenv("PA_MIN_SCORE", "65"))


def _swings(h, l, n=2):
    hs, ls = [], []
    for i in range(n, len(h) - n):
        if h[i] == h[i - n:i + n + 1].max():
            hs.append((i, h[i]))
        if l[i] == l[i - n:i + n + 1].min():
            ls.append((i, l[i]))
    return hs, ls


def _structure(d):
    """(+1 HH/HL, -1 LH/LL, 0 mixed ; BOS flag on the last close). Swings are confirmed 2 candles late: no look-ahead."""
    h, l, c = (d[k].values.astype(float) for k in "hlc")
    hs, ls = _swings(h, l)
    if len(hs) < 2 or len(ls) < 2:
        return 0, 0
    t = 1 if (hs[-1][1] > hs[-2][1] and ls[-1][1] > ls[-2][1]) else -1 if (hs[-1][1] < hs[-2][1] and ls[-1][1] < ls[-2][1]) else 0
    bos = 1 if c[-1] > hs[-1][1] else -1 if c[-1] < ls[-1][1] else 0
    return t, bos


def _prep(d1):
    o, h, l, c = (d1[k].values.astype(float) for k in "ohlc")
    rng, body = h - l, np.abs(c - o)
    avg_rng, avg_body = rng[-21:-1].mean(), body[-21:-1].mean()
    if not (avg_rng > 0 and avg_body > 0 and rng[-1] > 0):
        return None
    return dict(o=o, h=h, l=l, c=c, rng=rng, body=body, col=np.sign(c - o), ar=avg_rng, ab=avg_body,
                lw=(min(o[-1], c[-1]) - l[-1]) / rng[-1], uw=(h[-1] - max(o[-1], c[-1])) / rng[-1], pos=(c[-1] - l[-1]) / rng[-1])


def trend_engine(p, d1, s5):
    s1, bos1 = _structure(d1.iloc[-60:])
    if s5 == 0 or s1 != s5:
        return None
    sg, c, h, l, col = s5, p["c"], p["h"], p["l"], p["col"]
    disp = p["body"][-1] >= 1.2 * p["ab"] and col[-1] == sg and ((c[-1] > h[-2]) if sg == 1 else (c[-1] < l[-2]))
    if int((col[-8:-1] == -sg).sum()) < 2 or not disp:
        return None
    strong = p["pos"] >= 0.7 if sg == 1 else p["pos"] <= 0.3
    return dict(dir=sg, score=80 + (10 if bos1 == sg else 0) + (10 if strong else 0), strat="TREND WITH MOMENTUM",
                ev=["HH/HL" if sg == 1 else "LH/LL", "5M+1M structure agree", "pullback", "displacement"])


def breakout_engine(p, d1, s5):
    h, l, c = p["h"], p["l"], p["c"]
    hi, lo = h[-13:-1].max(), l[-13:-1].min()
    base = p["rng"][-41:-13].mean()
    if base <= 0 or (hi - lo) > 4 * base:
        return None                                   # no compression / consolidation
    up, dn = (c[-1] > hi and c[-2] <= hi), (c[-1] < lo and c[-2] >= lo)   # close beyond range; previous close still inside (not late)
    if not (up or dn):
        return None
    sg = 1 if up else -1
    strong = p["pos"] >= 0.7 if sg == 1 else p["pos"] <= 0.3
    if p["body"][-1] < 1.5 * p["ab"] or not strong:    # weak / wick-only breakouts rejected
        return None
    return dict(dir=sg, score=65 + (15 if s5 == sg else 0) + (10 if (hi - lo) <= 3 * base else 0) + (5 if p["body"][-1] >= 2 * p["ab"] else 0),
                strat="BREAKOUT", ev=["compression range", "close beyond range", "strong body", "not late"] + (["5M agrees"] if s5 == sg else []))


def reversal_engine(p, d1, s5):
    o, h, l, c, col = p["o"], p["h"], p["l"], p["c"], p["col"]
    lo20, hi20 = l[-21:-1].min(), h[-21:-1].max()
    sweep = 1 if (l[-1] < lo20 and c[-1] > lo20 and p["lw"] >= 0.5) else -1 if (h[-1] > hi20 and c[-1] < hi20 and p["uw"] >= 0.5) else 0
    hs, ls = _swings(h[-80:], l[-80:])
    hp, lp = [x[1] for x in hs], [x[1] for x in ls]
    tol = 0.3 * p["ar"]

    def zone(levels, px):
        return any(abs(px - lv) <= tol and sum(abs(x - lv) <= tol for x in levels) >= 2 for lv in levels)
    rej = 1 if (zone(lp, l[-1]) and p["lw"] >= 0.5) else -1 if (zone(hp, h[-1]) and p["uw"] >= 0.5) else 0
    if sweep and rej and sweep != rej:
        return None
    sg = sweep or rej
    if sg == 0 or col[-1] != sg:
        return None
    engulf = (c[-2] < o[-2] and c[-1] > o[-1] and o[-1] <= c[-2] and c[-1] >= o[-2]) if sg == 1 else (c[-2] > o[-2] and c[-1] < o[-1] and o[-1] >= c[-2] and c[-1] <= o[-2])
    pin = (p["lw"] >= 0.6) if sg == 1 else (p["uw"] >= 0.6)
    if not (engulf or pin):
        return None                                   # no candle confirmation -> no reversal
    hs2, ls2 = _swings(h[-30:], l[-30:])
    choch = (len(hs2) > 0 and c[-1] > hs2[-1][1]) if sg == 1 else (len(ls2) > 0 and c[-1] < ls2[-1][1])
    sc = 35 + (10 if (sweep and rej) else 0) + 25 + (15 if p["body"][-1] >= p["ab"] else 0) + (15 if choch else 0) - (15 if s5 == -sg else 0)
    return dict(dir=sg, score=sc, strat="REVERSAL", ev=["liquidity sweep" if sweep else "S/R rejection", "engulfing" if engulf else "pin/hammer"] + (["CHOCH"] if choch else []))


def timing_ok(p, sg):
    """Time-with-movement: a validator, not a direction predictor."""
    c, rng = p["c"], p["rng"]
    if (c[-1] - c[-6]) * sg > 4 * p["ar"]:
        return False                                   # exhausted / late move
    if rng[-5:].mean() < 0.4 * rng[-41:-5].mean():
        return False                                   # market inactive
    if (p["uw"] if sg == 1 else p["lw"]) >= 0.5:
        return False                                   # rejection wick against the entry
    return rng[-1] <= 3.5 * p["ar"]                    # no sudden spike


def run(d1, d5):
    """All engine results (or None) + master decision, computed once."""
    if len(d1) < 80 or len(d5) < 20:
        return {}, dict(direction="NO TRADE", reason="insufficient data")
    p = _prep(d1)
    if p is None:
        return {}, dict(direction="NO TRADE", reason="bad data")
    s5, _ = _structure(d5)
    res = {}
    for name, fn in (("trend", trend_engine), ("breakout", breakout_engine), ("reversal", reversal_engine)):
        try:
            res[name] = fn(p, d1, s5)
        except Exception:
            res[name] = None
    ok = {n: r for n, r in res.items() if r and r["score"] >= MIN_SCORE and timing_ok(p, r["dir"])}
    if not ok:
        return res, dict(direction="NO TRADE", reason="no validated setup")
    if len({r["dir"] for r in ok.values()}) > 1:
        return res, dict(direction="NO TRADE", reason="engines conflict")
    best = max(ok.values(), key=lambda r: r["score"])
    return res, dict(direction="CALL" if best["dir"] == 1 else "PUT", strategy=best["strat"], score=min(100, best["score"] + 5 * (len(ok) - 1)),
                     evidence=best["ev"], engines=list(ok))


def master(d1, d5):
    return run(d1, d5)[1]


def lab_votes(d1, d5):
    v = {"pa_trend": 0, "pa_breakout": 0, "pa_reversal": 0, "pa_trend_nt": 0, "pa_master": 0}
    try:
        res, m = run(d1, d5)
        p = _prep(d1)
        for key, name in (("pa_trend", "trend"), ("pa_breakout", "breakout"), ("pa_reversal", "reversal")):
            r = res.get(name)
            if r and r["score"] >= MIN_SCORE:
                if name == "trend":
                    v["pa_trend_nt"] = int(r["dir"])      # without timing filter: measures what the timing engine adds
                if timing_ok(p, r["dir"]):
                    v[key] = int(r["dir"])
        v["pa_master"] = 1 if m["direction"] == "CALL" else -1 if m["direction"] == "PUT" else 0
    except Exception:
        pass
    return v
