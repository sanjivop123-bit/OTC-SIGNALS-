"""Walk-forward backtest on REAL candles fetched from Quotex. No synthetic data. No look-ahead:
at step i only candles <= i are used; HTF candles are resampled from 1M using complete buckets only.
Entry = open of candle i+1, expiry = close of candle i+2 (2 minutes)."""
import pandas as pd
from . import config, strategy


def resample(df: pd.DataFrame, minutes: int) -> list:
    g = df.copy()
    g["b"] = (g["t"] // (minutes * 60)) * (minutes * 60)
    out = g.groupby("b").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), n=("t", "count"))
    out = out[out["n"] == minutes].reset_index().rename(columns={"b": "t"})
    return out[["t", "o", "h", "l", "c"]].to_dict("records")


def run(rows, payout=85.0, min_score=None, warmup=300) -> dict:
    df = pd.DataFrame(rows).sort_values("t").reset_index(drop=True)
    n = len(df)
    if n < warmup + 10:
        return {"error": f"Only {n} candles available; need at least {warmup + 10}. Backtest not reliable."}
    trades, last_i = [], -10**9
    for i in range(warmup, n - 2):
        if i - last_i < 5:
            continue
        w = df.iloc[: i + 1]
        if int(w["t"].iloc[-1]) + 60 != int(df["t"].iloc[i + 1]):   # gap in data
            continue
        d = strategy.analyse(w.tail(200).to_dict("records"), resample(w.tail(1500), 5)[-120:], resample(w.tail(1500), 15)[-120:],
                             None, min_score)
        if d.direction == "WAIT":
            continue
        e, x = float(df["o"].iloc[i + 1]), float(df["c"].iloc[i + 2])
        res = "DRAW" if x == e else ("WIN" if (x > e) == (d.direction == "CALL") else "LOSS")
        trades.append({"i": i, "t": int(df["t"].iloc[i]), "dir": d.direction, "res": res, "hour": (int(df["t"].iloc[i]) // 3600) % 24})
        last_i = i
    return summarize(trades, payout, n)


def _agg(ts, payout):
    w = sum(t["res"] == "WIN" for t in ts)
    l = sum(t["res"] == "LOSS" for t in ts)
    dr = sum(t["res"] == "DRAW" for t in ts)
    dec = w + l
    return {"trades": len(ts), "win": w, "loss": l, "draw": dr, "win_rate": round(100 * w / dec, 1) if dec else None,
            "pnl_units": round(w * payout / 100 - l, 2)}


def summarize(trades, payout, n_candles):
    rep = {"candles": n_candles, "payout_assumed": payout, "overall": _agg(trades, payout)}
    rep["call"] = _agg([t for t in trades if t["dir"] == "CALL"], payout)
    rep["put"] = _agg([t for t in trades if t["dir"] == "PUT"], payout)
    sess = {"Asia 00-08 UTC": range(0, 8), "Europe 08-16 UTC": range(8, 16), "US 16-24 UTC": range(16, 24)}
    rep["sessions"] = {k: _agg([t for t in trades if t["hour"] in v], payout) for k, v in sess.items()}
    half = len(trades) // 2
    rep["first_half"], rep["second_half_out_of_sample"] = _agg(trades[:half], payout), _agg(trades[half:], payout)
    streak = best = 0
    for t in trades:
        streak = streak + 1 if t["res"] == "LOSS" else 0
        best = max(best, streak)
    rep["max_consecutive_losses"] = best
    return rep


def to_text(asset, rep) -> str:
    if "error" in rep:
        return f"Backtest {asset}: {rep['error']}"
    o = rep["overall"]
    f = lambda a: f"{a['trades']}T {a['win']}W/{a['loss']}L/{a['draw']}D wr={a['win_rate']}%"
    return "\n".join([
        f"Backtest {asset} ({rep['candles']} real 1M candles, payout {rep['payout_assumed']}%)",
        f"Overall: {f(o)} PnL {o['pnl_units']}u",
        f"CALL: {f(rep['call'])}", f"PUT: {f(rep['put'])}",
        *[f"{k}: {f(v)}" for k, v in rep["sessions"].items()],
        f"Out-of-sample (2nd half): {f(rep['second_half_out_of_sample'])}",
        f"Max consecutive losses: {rep['max_consecutive_losses']}",
        "Strategy params were NOT tuned on this data. Past results do not guarantee future results."])
