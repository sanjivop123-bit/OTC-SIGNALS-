"""Python brain (light, price action only, NO indicators): the last gate before a signal is sent.
It does not look for new setups - it only VETOES setups that a trader would not take:
  1. chasing      : price already ran too far in the signal direction (trend signals)
  2. wall         : a strong previous high/low (touched 3+ times) sits right in front of the trade
  3. rejection    : the last candle has a long wick AGAINST the trade
  4. prev candle  : the previous candle was strong the other way and the last candle did not take it back
Input rows = closed 2M candles [{"t","o","h","l","c"}], newest last.  Env: BRAIN_MODE = filter (default) | shadow | off,
BRAIN_MAX_CHASE (4.5 ranges), BRAIN_WALL (0.5 ranges), BRAIN_WICK (0.45), BRAIN_PREV (0.6)."""
import os


def _f(name, default):
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def mode():
    m = os.getenv("BRAIN_MODE", "filter").strip().lower()
    return m if m in ("filter", "shadow", "off") else "filter"


def _pivots(c, k=2):
    hi, lo = [], []
    for i in range(k, len(c) - k):
        h, l = c[i]["h"], c[i]["l"]
        if all(h > c[j]["h"] for j in range(i - k, i)) and all(h >= c[j]["h"] for j in range(i + 1, i + k + 1)):
            hi.append((i, h))
        if all(l < c[j]["l"] for j in range(i - k, i)) and all(l <= c[j]["l"] for j in range(i + 1, i + k + 1)):
            lo.append((i, l))
    return hi, lo


def judge(direction, rows, reversal=False):
    """Returns (ok, reason). ok=False -> veto."""
    c = rows
    if not c or len(c) < 30:
        return True, "brain: not enough candles - no opinion"
    call = direction == "CALL"
    sign = 1 if call else -1
    last, prev = c[-1], c[-2]
    price = last["c"]
    rg = sum(x["h"] - x["l"] for x in c[-20:]) / 20.0
    if rg <= 0 or not price:
        return True, "brain: flat data - no opinion"
    lrg = max(last["h"] - last["l"], 1e-12)

    # 1) chasing (only for trend/momentum signals)
    if not reversal:
        run = sign * (price - c[-6]["o"]) / rg
        if run > _f("BRAIN_MAX_CHASE", 4.5):
            return False, f"brain: chasing - price already ran {run:.1f} ranges"

    # 2) wall: strong previous high/low right in front of the trade
    hi, lo = _pivots(c[:-1], 2)
    pts = [p for _, p in (hi if call else lo)][-14:]
    tol, wall_dist = 0.3 * rg, _f("BRAIN_WALL", 0.5) * rg
    for p in pts:
        ahead = (p - price) if call else (price - p)
        if 0 < ahead <= wall_dist:
            touches = sum(1 for q in pts if abs(q - p) <= tol)
            if touches >= 3 and not reversal:
                return False, f"brain: strong {'resistance' if call else 'support'} (touched {touches}x) right in front"

    # 3) rejection wick against the trade on the last candle
    top, bot = max(last["o"], last["c"]), min(last["o"], last["c"])
    against = (last["h"] - top) if call else (bot - last["l"])
    if against / lrg >= _f("BRAIN_WICK", 0.45):
        return False, f"brain: last candle shows a {against / lrg * 100:.0f}% wick against the trade"

    # 4) previous candle strongly the other way and not taken back
    pbody = abs(prev["c"] - prev["o"]) / max(prev["h"] - prev["l"], 1e-12)
    prev_against = (prev["c"] < prev["o"]) if call else (prev["c"] > prev["o"])
    if not reversal and prev_against and pbody >= _f("BRAIN_PREV", 0.6):
        taken_back = (last["c"] > prev["o"]) if call else (last["c"] < prev["o"])
        if not taken_back:
            return False, "brain: previous candle was strong against the trade and was not taken back"

    return True, "brain: ok"
