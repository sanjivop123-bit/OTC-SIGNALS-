'''Stronger trend signals: a signal must ALSO agree with the 5-minute trend (EMA 5 vs EMA 13 on 5M candles built
from the 1M candles, price on the same side). Fewer signals, fewer counter-trend entries. TREND_5M=0 turns it off.'''
import os
from . import trend_engine as te


def _five_min(c, direction):
    by = {}
    for x in c:
        by.setdefault(x['t'] // 300, []).append(x)
    closes = [g[-1]['c'] for k, g in sorted(by.items()) if len(g) == 5]   # complete 5M candles only
    if len(closes) < 14:
        return None   # not enough history yet: do not block
    e5, e13 = te._ema(closes, 5)[-1], te._ema(closes, 13)[-1]
    last = closes[-1]
    return (e5 > e13 and last > e13) if direction == 'CALL' else (e5 < e13 and last < e13)


def apply():
    prev = te.evaluate

    def evaluate(c):
        r = prev(c)
        if not r or os.environ.get('TREND_5M', '1') == '0':
            return r
        ok = _five_min(c, r['direction'])
        if ok is False:
            r['trend_ok'] = False
        elif ok:
            r['analysis'] += ' The 5-minute trend agrees.'
        return r

    te.evaluate = evaluate
