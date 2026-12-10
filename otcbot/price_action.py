"""Price-action engines (raw OHLC only, NO indicators) + master decision + shadow tracker.
Engines: trend (structure + displacement), breakout (level + closed break), reversal (rejection + structure shift),
time/movement (timing filter). The master engine returns CALL, PUT or NO TRADE. Scores are NOT win probabilities.
Shadow mode: signals are only logged and scored against later candles; nothing is sent to Telegram."""
import logging
import os
import time

log = logging.getLogger(__name__)


def _f(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


PA_MIN_SCORE = _f('PA_MIN_SCORE', 65)
PA_COOLDOWN = _f('PA_COOLDOWN_SEC', 300)


def avg_range(c, n=20):
    w = c[-n:]
    return sum(x['h'] - x['l'] for x in w) / len(w) if w else 0.0


def swings(c, k=2):
    """Confirmed fractal swings (needs k candles after) -> [(index, 'H'|'L', price)]. No future data."""
    out = []
    for i in range(k, len(c) - k):
        if all(c[i]['h'] > c[j]['h'] for j in range(i - k, i)) and all(c[i]['h'] >= c[j]['h'] for j in range(i + 1, i + k + 1)):
            out.append((i, 'H', c[i]['h']))
        if all(c[i]['l'] < c[j]['l'] for j in range(i - k, i)) and all(c[i]['l'] <= c[j]['l'] for j in range(i + 1, i + k + 1)):
            out.append((i, 'L', c[i]['l']))
    if len(out) < 4 and k > 1:   # very smooth data: fall back to 1-candle swings
        return swings(c, 1)
    return out


def structure(c):
    sw = swings(c)
    hs = [p for _, t, p in sw if t == 'H'][-3:]
    ls = [p for _, t, p in sw if t == 'L'][-3:]
    bias = 0
    if len(hs) >= 2 and len(ls) >= 2:
        if hs[-1] > hs[-2] and ls[-1] > ls[-2]:
            bias = 1
        elif hs[-1] < hs[-2] and ls[-1] < ls[-2]:
            bias = -1
    hi_i = [i for i, t, _ in sw if t == 'H'][-1:]
    lo_i = [i for i, t, _ in sw if t == 'L'][-1:]
    return {'bias': bias, 'last_high': hs[-1] if hs else None, 'last_low': ls[-1] if ls else None, 'sw': sw,
            'high_i': hi_i[0] if hi_i else None, 'low_i': lo_i[0] if lo_i else None}


def _body(x):
    return abs(x['c'] - x['o'])


def _rng(x):
    return x['h'] - x['l']


def data_ok(c, now=None):
    """Data-quality filter: enough candles, no gaps/duplicates in the last 30, no absurd jump."""
    if len(c) < 40:
        return 'not enough candles'
    ts = [x['t'] for x in c[-30:]]
    if any(b - a != 60 for a, b in zip(ts, ts[1:])):
        return 'gap or duplicate candle'
    avg = avg_range(c)
    if avg > 0 and any(abs(b['o'] - a['c']) > 8 * avg for a, b in zip(c[-30:], c[-29:])):
        return 'abnormal price jump'
    if now is not None and now - (c[-1]['t'] + 60) > 45:
        return 'stale data'
    return None


def trend_engine(c):
    st = structure(c)
    if st['bias'] == 0:
        return None
    avg = avg_range(c)
    if avg <= 0:
        return None
    side = 'CALL' if st['bias'] > 0 else 'PUT'
    sgn = 1 if side == 'CALL' else -1
    last3 = c[-3:]
    net = (last3[-1]['c'] - last3[0]['o']) * sgn
    strong = sum(1 for x in last3 if (x['c'] - x['o']) * sgn > 0 and _body(x) >= 0.5 * _rng(x))
    disp = net >= 1.2 * avg and strong >= 2
    L = c[-1]
    pos = (L['c'] - L['l']) / _rng(L) if _rng(L) else 0.5
    close_ok = (L['c'] - L['o']) * sgn > 0 and ((pos >= 0.65) if sgn > 0 else (pos <= 0.35))
    ref = st['last_low'] if sgn > 0 else st['last_high']
    ri = st['low_i'] if sgn > 0 else st['high_i']
    pullback_ok = ref is not None and ri is not None and all((x['c'] - ref) * sgn > 0 for x in c[ri + 1:])
    price = L['c']
    obst = [p for _, t, p in st['sw'][-12:] if (t == 'H' if sgn > 0 else t == 'L') and (p - price) * sgn > 0]
    obstacle = bool(obst) and min(abs(p - price) for p in obst) < 0.5 * avg
    if not (disp and close_ok and pullback_ok) or obstacle:
        return None
    bos = (price > st['last_high']) if sgn > 0 else (price < st['last_low'])
    score = 65 + (10 if net >= 2 * avg else 0) + (5 if strong == 3 else 0) + (5 if bos else 0)
    why = ['HH+HL' if sgn > 0 else 'LH+LL', 'displacement', 'close confirmed'] + (['BOS'] if bos else [])
    return {'strategy': 'trend', 'side': side, 'score': min(score, 95), 'why': why}


def _level(c, kind, avg):
    """Most-tested swing level in candles [-45:-2] (>=2 touches). kind 'H' resistance, 'L' support."""
    base = len(c) - 45 if len(c) > 45 else 0
    cand = [p for i, t, p in swings(c) if t == kind and base <= i < len(c) - 2]
    best, best_n = None, 0
    for p in cand:
        key = 'h' if kind == 'H' else 'l'
        n = sum(1 for x in c[base:-1] if abs(x[key] - p) <= 0.25 * avg)
        if n > best_n:
            best, best_n = p, n
    return best if best_n >= 2 else None


def breakout_engine(c):
    avg = avg_range(c)
    if avg <= 0:
        return None
    L, P = c[-1], c[-2]
    res, sup = _level(c[:-1], 'H', avg), _level(c[:-1], 'L', avg)
    if res is not None:
        pos = (L['c'] - L['l']) / _rng(L) if _rng(L) else 0
        if (L['c'] > res + 0.15 * avg and _body(L) >= 0.5 * _rng(L) and pos >= 0.7 and P['c'] <= res + 0.05 * avg
                and L['c'] - res <= 1.5 * avg):
            sc = 65 + (10 if _body(L) >= 0.7 * _rng(L) else 0) + (5 if avg_range(c[-9:-1], 8) < 0.8 * avg else 0)
            return {'strategy': 'breakout', 'side': 'CALL', 'score': min(sc, 95), 'why': ['resistance break', 'close beyond level', 'strong body']}
    if sup is not None:
        pos = (L['h'] - L['c']) / _rng(L) if _rng(L) else 0
        if (L['c'] < sup - 0.15 * avg and _body(L) >= 0.5 * _rng(L) and pos >= 0.7 and P['c'] >= sup - 0.05 * avg
                and sup - L['c'] <= 1.5 * avg):
            sc = 65 + (10 if _body(L) >= 0.7 * _rng(L) else 0) + (5 if avg_range(c[-9:-1], 8) < 0.8 * avg else 0)
            return {'strategy': 'breakout', 'side': 'PUT', 'score': min(sc, 95), 'why': ['support break', 'close beyond level', 'strong body']}
    return None


def reversal_engine(c):
    avg = avg_range(c)
    if avg <= 0:
        return None
    L, P = c[-1], c[-2]
    st = structure(c[:-1])
    sup, res = _level(c[:-1], 'L', avg), _level(c[:-1], 'H', avg)
    prev_hi, prev_lo = max(x['h'] for x in c[-3:-1]), min(x['l'] for x in c[-3:-1])
    if sup is not None and st['bias'] <= 0 and sup - 1.0 * avg <= L['l'] <= sup + 0.3 * avg and L['c'] > sup:
        pin = (min(L['o'], L['c']) - L['l']) >= 2 * max(_body(L), 1e-12) and (min(L['o'], L['c']) - L['l']) >= 0.5 * _rng(L)
        eng = L['c'] > L['o'] and P['c'] < P['o'] and L['c'] >= P['o']
        if (pin or eng) and L['c'] > L['o'] and L['c'] > prev_hi:
            sc = 65 + (10 if L['l'] < sup else 0) + (5 if pin and eng else 0)
            return {'strategy': 'reversal', 'side': 'CALL', 'score': min(sc, 95),
                    'why': ['support rejection'] + (['liquidity sweep'] if L['l'] < sup else []) + ['structure shift up']}
    if res is not None and st['bias'] >= 0 and res - 0.3 * avg <= L['h'] <= res + 1.0 * avg and L['c'] < res:
        pin = (L['h'] - max(L['o'], L['c'])) >= 2 * max(_body(L), 1e-12) and (L['h'] - max(L['o'], L['c'])) >= 0.5 * _rng(L)
        eng = L['c'] < L['o'] and P['c'] > P['o'] and L['c'] <= P['o']
        if (pin or eng) and L['c'] < L['o'] and L['c'] < prev_lo:
            sc = 65 + (10 if L['h'] > res else 0) + (5 if pin and eng else 0)
            return {'strategy': 'reversal', 'side': 'PUT', 'score': min(sc, 95),
                    'why': ['resistance rejection'] + (['liquidity sweep'] if L['h'] > res else []) + ['structure shift down']}
    return None


def time_movement(c):
    """Timing/movement filter (raw price changes only). state: strong_up/strong_down or a reject reason."""
    avg = avg_range(c)
    if avg <= 0:
        return {'state': 'inactive', 'bias': 0}
    last5 = c[-5:]
    net = c[-1]['c'] - c[-6]['c']
    ups = sum(1 for x in last5 if x['c'] > x['o'])
    window = c[-10:]
    if max(x['h'] for x in window) - min(x['l'] for x in window) < 2.0 * avg:
        return {'state': 'sideways', 'bias': 0}
    if _rng(c[-1]) > 4 * avg:
        return {'state': 'unstable spike', 'bias': 0}
    if abs(net) > 4 * avg:
        return {'state': 'exhausted', 'bias': 1 if net > 0 else -1}
    if abs(net) < 0.5 * avg:
        return {'state': 'weak', 'bias': 0}
    if ups >= 3 and net > 0:
        return {'state': 'strong_up', 'bias': 1}
    if ups <= 2 and net < 0:
        return {'state': 'strong_down', 'bias': -1}
    return {'state': 'mixed', 'bias': 0}


def master(c, now=None):
    """Returns {'side': 'CALL'|'PUT'|None, 'score', 'strategies', 'why', 'reason'}. None side = NO TRADE."""
    bad = data_ok(c, now)
    if bad:
        return {'side': None, 'reason': bad}
    sigs = [s for s in (trend_engine(c), breakout_engine(c), reversal_engine(c)) if s]
    if not sigs:
        return {'side': None, 'reason': 'no setup'}
    if len({s['side'] for s in sigs}) > 1:
        return {'side': None, 'reason': 'engines conflict'}
    tm = time_movement(c)
    keep = []
    for s in sigs:
        want = 1 if s['side'] == 'CALL' else -1
        if s['strategy'] == 'reversal':
            ok = tm['state'] not in ('sideways', 'unstable spike', 'inactive')
        elif s['strategy'] == 'breakout':   # a break usually follows compression, so a quiet last-5 is fine
            ok = tm['bias'] != -want and tm['state'] not in ('exhausted', 'unstable spike', 'inactive')
        else:
            ok = tm['bias'] == want and tm['state'] in ('strong_up', 'strong_down')
        if ok:
            keep.append(s)
    if not keep:
        return {'side': None, 'reason': 'timing: ' + tm['state']}
    best = max(keep, key=lambda s: s['score'])
    score = min(100, best['score'] + 5 * (len(keep) - 1))
    if score < PA_MIN_SCORE:
        return {'side': None, 'reason': 'score %d below %d' % (score, PA_MIN_SCORE)}
    return {'side': best['side'], 'score': score, 'strategies': [s['strategy'] for s in keep],
            'why': best['why'] + ['movement ' + tm['state']], 'reason': ''}


class Shadow:
    """Runs the master engine next to the live bot, logs signals and scores them on later candles (no Telegram)."""

    def __init__(self):
        self.pending, self.last = {}, {}
        self.tally = {}
        self.done = 0

    def observe(self, asset, rows, entry_ts=None):
        try:
            self._resolve(asset, rows)
            m = master(rows, time.time())
            ts = rows[-1]['t'] + 60
            if m['side'] and time.time() - self.last.get(asset, 0) >= PA_COOLDOWN and (asset, ts) not in self.pending:
                self.last[asset] = time.time()
                m['entry'] = ts
                self.pending[(asset, ts)] = m
                log.info('PA-SHADOW signal %s %s %s score %d [%s]', asset, m['side'], '+'.join(m['strategies']), m['score'], ', '.join(m['why'][:4]))
        except Exception:  # never break the live bot
            log.exception('PA shadow error')

    def _resolve(self, asset, rows):
        by_t = {x['t']: x for x in rows}
        for key in [k for k in self.pending if k[0] == asset]:
            ts = key[1]
            ent, exp = by_t.get(ts), by_t.get(ts + 60)
            if ent and exp:
                m = self.pending.pop(key)
                diff = exp['c'] - ent['o']
                res = 'DRAW' if diff == 0 else ('WIN' if (diff > 0) == (m['side'] == 'CALL') else 'LOSS')
                for name in ['MASTER'] + m['strategies']:
                    t = self.tally.setdefault(name, {'WIN': 0, 'LOSS': 0, 'DRAW': 0})
                    t[res] += 1
                self.done += 1
                log.info('PA-SHADOW result %s %s %s -> %s', asset, m['side'], '+'.join(m['strategies']), res)
                if self.done % 10 == 0:
                    log.info('PA-SHADOW tally: ' + ' | '.join('%s W%d/L%d (%s)' % (n, t['WIN'], t['LOSS'],
                             ('%.0f%%' % (100 * t['WIN'] / (t['WIN'] + t['LOSS']))) if t['WIN'] + t['LOSS'] else 'n/a')
                             for n, t in self.tally.items()))
            elif rows and rows[-1]['t'] > ts + 300:
                self.pending.pop(key, None)
