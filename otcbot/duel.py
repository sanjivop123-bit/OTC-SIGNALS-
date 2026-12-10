"""Bull-vs-Bear duel for a 2-minute trade.
Every indicator/strategy votes for UP (bull) and for DOWN (bear) with a weight; both sides are added up and compared.
A signal is allowed only when one side clearly dominates; when both sides are close ("both can happen") there is NO signal.
Works on closed 1M candles only (2M and 5M candles are built from them). Read-only, never places orders."""
import os


def _f(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


DUEL_MIN = _f('DUEL_MIN_POINTS', 14)    # winning side needs at least this many points
DUEL_RATIO = _f('DUEL_RATIO', 2.5)      # ... and at least this many times the losing side


def _ema(v, n):
    if len(v) < n:
        return []
    k = 2 / (n + 1)
    out = [sum(v[:n]) / n]
    for x in v[n:]:
        out.append(x * k + out[-1] * (1 - k))
    return out


def _rsi(v, n=14):
    if len(v) < n + 1:
        return None
    d = [b - a for a, b in zip(v, v[1:])]
    g = sum(max(x, 0) for x in d[:n]) / n
    lo = sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]:
        g = (g * (n - 1) + max(x, 0)) / n
        lo = (lo * (n - 1) + max(-x, 0)) / n
    if g == 0 and lo == 0:
        return 50.0
    return 100.0 if lo == 0 else 100 - 100 / (1 + g / lo)


def _macd(v):
    fast, slow = _ema(v, 12), _ema(v, 26)
    if not slow:
        return None
    line = [a - b for a, b in zip(fast[len(fast) - len(slow):], slow)]
    sig = _ema(line, 9)
    if len(sig) < 2:
        return None
    hist = [a - b for a, b in zip(line[len(line) - len(sig):], sig)]
    return hist[-1], hist[-2]


def _stoch(c, k=14, d=3):
    if len(c) < k + d:
        return None
    ks = []
    for j in range(d):
        w = c[len(c) - k - (d - 1 - j): len(c) - (d - 1 - j)]
        hh, ll = max(x['h'] for x in w), min(x['l'] for x in w)
        ks.append(100 * (w[-1]['c'] - ll) / (hh - ll) if hh > ll else 50.0)
    return ks[-1], sum(ks) / d


def _boll_pb(closes, n=20, m=2):
    if len(closes) < n:
        return None
    w = closes[-n:]
    mean = sum(w) / n
    sd = (sum((x - mean) ** 2 for x in w) / n) ** 0.5
    if sd == 0:
        return 0.5
    return (closes[-1] - (mean - m * sd)) / (2 * m * sd)


def _dmi(c, n=14):
    if len(c) < 2 * n + 2:
        return None
    tr, pdm, mdm = [], [], []
    for i in range(1, len(c)):
        up, dn = c[i]['h'] - c[i - 1]['h'], c[i - 1]['l'] - c[i]['l']
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        tr.append(max(c[i]['h'] - c[i]['l'], abs(c[i]['h'] - c[i - 1]['c']), abs(c[i]['l'] - c[i - 1]['c'])))
    atr, p, m = sum(tr[:n]), sum(pdm[:n]), sum(mdm[:n])
    dxs, last = [], (0.0, 0.0)
    for i in range(n, len(tr)):
        atr = atr - atr / n + tr[i]
        p = p - p / n + pdm[i]
        m = m - m / n + mdm[i]
        pdi, mdi = (100 * p / atr, 100 * m / atr) if atr else (0.0, 0.0)
        dxs.append(100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0.0)
        last = (pdi, mdi)
    adx = sum(dxs[-n:]) / len(dxs[-n:])
    return last[0], last[1], adx


def _agg(c, sec):
    k, out = sec // 60, {}
    for x in c:
        out.setdefault(x['t'] // sec, []).append(x)
    res = []
    for _, v in sorted(out.items()):
        if len(v) == k:
            res.append({'t': v[0]['t'], 'o': v[0]['o'], 'h': max(y['h'] for y in v), 'l': min(y['l'] for y in v), 'c': v[-1]['c']})
    return res


def _tf_trend(c, sec):
    cl = [x['c'] for x in _agg(c, sec)]
    f, s = _ema(cl, 5), _ema(cl, 13)
    if not s:
        return None
    return 1 if f[-1] > s[-1] else -1


def duel(c):
    """c: closed 1M candles oldest->newest. Returns dict with side CALL/PUT/None, both totals and a short tag."""
    if len(c) < 60:
        return None
    closes = [x['c'] for x in c]
    price = closes[-1]
    pts, why = {'CALL': 0.0, 'PUT': 0.0}, {'CALL': [], 'PUT': []}

    def add(side, p, label):
        pts[side] += p
        why[side].append(label)

    e9, e21, e50 = _ema(closes, 9)[-1], _ema(closes, 21)[-1], _ema(closes, 50)[-1]
    # 1) EMA stack
    if e9 > e21 > e50:
        add('CALL', 2, 'EMA 9>21>50')
    elif e9 < e21 < e50:
        add('PUT', 2, 'EMA 9<21<50')
    elif e9 > e21:
        add('CALL', 1, 'EMA 9>21')
    else:
        add('PUT', 1, 'EMA 9<21')
    # 2) price vs EMA21
    add('CALL' if price > e21 else 'PUT', 1, 'price vs EMA21')
    # 3) MACD histogram and its slope
    mc = _macd(closes)
    if mc:
        h, hp = mc
        if h > 0 and h > hp:
            add('CALL', 2, 'MACD rising')
        elif h > 0:
            add('CALL', 1, 'MACD positive'); add('PUT', 1, 'MACD fading')
        elif h < 0 and h < hp:
            add('PUT', 2, 'MACD falling')
        else:
            add('PUT', 1, 'MACD negative'); add('CALL', 1, 'MACD recovering')
    # 4) RSI: trend zone, but exhaustion votes the other way
    r = _rsi(closes)
    if r is not None:
        if r >= 75:
            add('PUT', 1, 'RSI overbought')
        elif r > 55:
            add('CALL', 1, 'RSI bullish')
        elif r <= 25:
            add('CALL', 1, 'RSI oversold')
        elif r < 45:
            add('PUT', 1, 'RSI bearish')
    # 5) Stochastic
    st = _stoch(c)
    if st:
        k, d = st
        if k < 20:
            add('CALL', 1, 'Stoch oversold')
        elif k > 80:
            add('PUT', 1, 'Stoch overbought')
        elif k > d:
            add('CALL', 1, 'Stoch K>D')
        else:
            add('PUT', 1, 'Stoch K<D')
    # 6) Bollinger %B
    pb = _boll_pb(closes)
    if pb is not None:
        if pb > 1:
            add('PUT', 1, 'above upper band')
        elif pb < 0:
            add('CALL', 1, 'below lower band')
        elif pb >= 0.5:
            add('CALL', 1, 'upper half of band')
        else:
            add('PUT', 1, 'lower half of band')
    # 7) DMI/ADX: who is stronger and how strong the trend is
    dm = _dmi(c)
    if dm:
        pdi, mdi, adx = dm
        w = 2 if adx >= 25 else 1
        add('CALL' if pdi > mdi else 'PUT', w, '+DI/-DI')
    # 8) market structure (last 4 swings)
    seg = c[-4:]
    if all(b['h'] > a['h'] and b['l'] > a['l'] for a, b in zip(seg, seg[1:])):
        add('CALL', 2, 'higher highs/lows')
    elif all(b['h'] < a['h'] and b['l'] < a['l'] for a, b in zip(seg, seg[1:])):
        add('PUT', 2, 'lower highs/lows')
    # 9) candle momentum + engulfing + wick rejection
    last3 = c[-3:]
    if all(x['c'] > x['o'] for x in last3):
        add('CALL', 1, '3 green candles')
    elif all(x['c'] < x['o'] for x in last3):
        add('PUT', 1, '3 red candles')
    a, b = c[-2], c[-1]
    if b['c'] > b['o'] and a['c'] < a['o'] and b['c'] >= a['o'] and b['o'] <= a['c']:
        add('CALL', 1, 'bullish engulfing')
    elif b['c'] < b['o'] and a['c'] > a['o'] and b['c'] <= a['o'] and b['o'] >= a['c']:
        add('PUT', 1, 'bearish engulfing')
    rng = b['h'] - b['l']
    if rng > 0:
        body = abs(b['c'] - b['o'])
        up_w, lo_w = b['h'] - max(b['c'], b['o']), min(b['c'], b['o']) - b['l']
        if up_w > 2 * body and up_w > 0.5 * rng:
            add('PUT', 1, 'upper wick rejection')
        elif lo_w > 2 * body and lo_w > 0.5 * rng:
            add('CALL', 1, 'lower wick rejection')
    # 10) short momentum (ROC over 5 candles)
    add('CALL' if closes[-1] > closes[-6] else 'PUT', 1, 'ROC 5')
    # 11) higher timeframes: 2M is the trade horizon, 5M the bigger picture
    t2, t5 = _tf_trend(c, 120), _tf_trend(c, 300)
    if t2:
        add('CALL' if t2 > 0 else 'PUT', 2, '2M trend')
    if t5:
        add('CALL' if t5 > 0 else 'PUT', 2, '5M trend')

    bull, bear = pts['CALL'], pts['PUT']
    hi, lo = max(bull, bear), min(bull, bear)
    side = None
    if hi >= DUEL_MIN and hi >= DUEL_RATIO * max(lo, 1):
        side = 'CALL' if bull > bear else 'PUT'
    return {'side': side, 'bull': bull, 'bear': bear, 'why': why[side] if side else [],
            'tag': 'Bulls %d vs Bears %d' % (round(bull), round(bear))}
