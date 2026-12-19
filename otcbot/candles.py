"""Candle-strength rules: two strong candles for momentum, wick rejection for reversals."""
import os


def _f(name, default):
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def _m(c):
    rng = max(c["h"] - c["l"], 1e-12)
    top, bot = max(c["o"], c["c"]), min(c["o"], c["c"])
    return {"body": (top - bot) / rng, "up": (c["h"] - top) / rng, "lo": (bot - c["l"]) / rng,
            "clv": (c["c"] - c["l"]) / rng, "bull": c["c"] > c["o"], "bear": c["c"] < c["o"]}


def check(c1, direction, reversal):
    """Returns (ok, reject_reason, note_for_the_AI) using the last two closed candles."""
    pc, lc = c1[-2], c1[-1]
    p, l = _m(pc), _m(lc)
    body_min, clv_min, wick_min = _f("CANDLE_BODY", 0.5), _f("CANDLE_CLV", 0.65), _f("CANDLE_WICK", 0.3)
    call = direction == "CALL"
    buy = (p["clv"] + l["clv"]) / 2   # 100% = buyers closed at the top of the range, 0% = sellers at the bottom
    note = ("previous candle: open %s high %s low %s close %s, body %.0f%% of range, upper wick %.0f%%, lower wick %.0f%%; "
            "last candle: open %s high %s low %s close %s, body %.0f%%, upper wick %.0f%%, lower wick %.0f%%; "
            "buyers dominate %.0f%% vs sellers %.0f%% (closes within the ranges)"
            % (pc["o"], pc["h"], pc["l"], pc["c"], p["body"] * 100, p["up"] * 100, p["lo"] * 100,
               lc["o"], lc["h"], lc["l"], lc["c"], l["body"] * 100, l["up"] * 100, l["lo"] * 100,
               buy * 100, (1 - buy) * 100))
    if not reversal:   # trend with momentum: two strong candles in the same direction, the second closing beyond the first
        if call:
            ok = (p["bull"] and l["bull"] and min(p["body"], l["body"]) >= body_min
                  and min(p["clv"], l["clv"]) >= clv_min and lc["c"] > pc["c"])
        else:
            ok = (p["bear"] and l["bear"] and min(p["body"], l["body"]) >= body_min
                  and max(p["clv"], l["clv"]) <= 1 - clv_min and lc["c"] < pc["c"])
        return ok, "momentum needs 2 strong %s candles" % ("bullish" if call else "bearish"), note
    if call:           # reversal up: buyers rejected the lows (long lower wick) and the last candle closes strong
        ok = l["bull"] and l["clv"] >= 0.6 and max(p["lo"], l["lo"]) >= wick_min and (p["bear"] or p["lo"] >= wick_min)
    else:              # reversal down: sellers rejected the highs (long upper wick) and the last candle closes weak
        ok = l["bear"] and l["clv"] <= 0.4 and max(p["up"], l["up"]) >= wick_min and (p["bull"] or p["up"] >= wick_min)
    return ok, "reversal needs a long %s wick and a strong %s close" % ("lower" if call else "upper", "bullish" if call else "bearish"), note
