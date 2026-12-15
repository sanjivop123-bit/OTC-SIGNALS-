'''Stronger trend signals + learning loop.
1. A signal must ALSO agree with the 5-minute trend (TREND_5M=0 turns it off).
2. ADAPTIVE DIRECTION FILTER: if CALL (or PUT) signals won less than TREND_MIN_DIR_WIN % (default 52) over the last
   3 days (min 60 settled), that direction is paused. After 3 days the old results age out and it is tested again.
3. Every trend signal logs its features (RSI, volatility, EMA gap) in table trend_feat.
4. /analyze (admin): win rate by direction / score / hour (IST) / RSI / volatility / EMA gap, plus better and worse zones.'''
import asyncio
import os
import time
from . import trend_engine as te
from . import trend_results as tr

NL = chr(10)
FEAT = {}
REG = {}
DDL = 'CREATE TABLE IF NOT EXISTS trend_feat(k TEXT PRIMARY KEY, rsi REAL, atrp REAL, gap REAL)'
READY = {}


def _min_dir():
    try:
        return float(os.environ.get('TREND_MIN_DIR_WIN', '52'))
    except ValueError:
        return 52.0


def allowed(direction):
    n, p = REG.get(direction, (0, 100.0))
    return n < 60 or p >= _min_dir()


async def _refresh(db):
    q = ("SELECT direction, result, COUNT(*) AS n FROM trend_signals WHERE created_ts >= ? "
         "AND result IN ('WIN','LOSS') GROUP BY direction, result")
    while True:
        try:
            d = {}
            for r in await db.fetch(q, int(time.time()) - 3 * 86400):
                x = d.setdefault(r['direction'], [0, 0])
                x[0 if r['result'] == 'WIN' else 1] += int(r['n'])
            for k, (w, l) in d.items():
                REG[k] = (w + l, 100.0 * w / (w + l))
        except Exception:  # noqa
            pass
        await asyncio.sleep(300)


async def _ensure(db):
    if not READY.get('t'):
        await db.exec(DDL)
        READY['t'] = True


def _five_min(c, direction):
    by = {}
    for x in c:
        by.setdefault(x['t'] // 300, []).append(x)
    closes = [g[-1]['c'] for k, g in sorted(by.items()) if len(g) == 5]
    if len(closes) < 14:
        return None
    e5, e13 = te._ema(closes, 5)[-1], te._ema(closes, 13)[-1]
    last = closes[-1]
    return (e5 > e13 and last > e13) if direction == 'CALL' else (e5 < e13 and last < e13)


def _pct(rs):
    n = len(rs)
    w = sum(1 for r in rs if r['result'] == 'WIN')
    return n, (100.0 * w / n if n else 0.0)


async def analyze(self, u, c):
    if not self.is_admin(u.effective_user.id):
        return
    await _ensure(self.db)
    q = ("SELECT s.asset, s.direction, s.score, s.entry_ts, s.result, f.rsi, f.atrp, f.gap FROM trend_signals s "
         "LEFT JOIN trend_feat f ON f.k = s.k WHERE s.result IN ('WIN','LOSS') AND s.created_ts >= ? "
         "ORDER BY s.created_ts DESC LIMIT 5000")
    rows = [dict(r) for r in await self.db.fetch(q, int(time.time()) - 14 * 86400)]
    if len(rows) < 30:
        return await u.message.reply_text('Only %d settled trend signals so far. Need 30+.' % len(rows))
    n0, p0 = _pct(rows)
    out = ['📊 TREND SIGNALS ANALYSIS (last 14 days)', 'All: %.1f%% win (%d signals)' % (p0, n0), '']
    zones = []

    def group(title, key, fmt=str, minn=20, top=None):
        g = {}
        for r in rows:
            k = key(r)
            if k is not None:
                g.setdefault(k, []).append(r)
        items = sorted(((k, ) + _pct(v) for k, v in g.items() if len(v) >= minn), key=lambda x: -x[2])
        if top:
            items = items[:top] + [i for i in items[-top:] if i not in items[:top]]
        out.append(title + ': ' + ' | '.join('%s %.0f%% (%d)' % (fmt(k), p, n) for k, n, p in items))
        for k, n, p in items:
            if n >= 40:
                zones.append((p, n, '%s %s' % (title, fmt(k))))

    group('Direction', lambda r: r['direction'])
    group('Score', lambda r: r['score'], minn=10)
    group('Hour IST', lambda r: ((int(r['entry_ts']) + 19800) // 3600) % 24, fmt=lambda h: '%02d:00' % h, top=4)
    withf = [r for r in rows if r['rsi'] is not None]
    if len(withf) >= 150:
        out.append('')
        out.append('Feature data: %d signals' % len(withf))
        for key, name in (('rsi', 'RSI (in signal direction)'), ('atrp', 'Volatility'), ('gap', 'EMA9-21 gap')):
            srt = sorted(withf, key=lambda r: r[key])
            t = len(srt) // 3
            parts = (('low', srt[:t]), ('mid', srt[t:2 * t]), ('high', srt[2 * t:]))
            res = []
            for lab, part in parts:
                n, p = _pct(part)
                res.append('%s %.0f%% (%d)' % (lab, p, n))
                zones.append((p, n, '%s %s' % (name, lab)))
            out.append(name + ': ' + ' | '.join(res))
    else:
        out.append('')
        out.append('Feature data (RSI / volatility / EMA gap): %d of 150 signals collected, check again later.' % len(withf))
    good = sorted((z for z in zones if z[1] >= 60 and z[0] >= p0 + 4), reverse=True)[:3]
    bad = sorted(z for z in zones if z[1] >= 60 and z[0] <= p0 - 4)[:3]
    out.append('')
    out.append('Better zones: ' + (' | '.join('%s %.0f%%' % (z[2], z[0]) for z in good) or 'none clear'))
    out.append('Worse zones: ' + (' | '.join('%s %.0f%%' % (z[2], z[0]) for z in bad) or 'none clear'))
    out.append('')
    out.append('Direction filter (3 days, min %.0f%%): ' % _min_dir() + ' | '.join(
        '%s %.0f%% (%d) %s' % (k, REG[k][1], REG[k][0], 'ON' if allowed(k) else 'PAUSED') for k in sorted(REG)))
    await u.message.reply_text(NL.join(out)[:4000])


def apply():
    prev = te.evaluate

    def evaluate(c):
        r = prev(c)
        if not r:
            return r
        try:
            closes = [x['c'] for x in c]
            sgn = 1 if r['direction'] == 'CALL' else -1
            rsi = te._rsi(closes)
            rsi = 50.0 if rsi is None else (rsi if sgn == 1 else 100 - rsi)
            e9, e21 = te._ema(closes, 9)[-1], te._ema(closes, 21)[-1]
            atr = sum(x['h'] - x['l'] for x in c[-14:]) / 14
            r['feat'] = (rsi, atr / closes[-1] * 100, (e9 - e21) / closes[-1] * 100 * sgn)
        except Exception:  # noqa
            pass
        if not allowed(r['direction']):
            r['trend_ok'] = False
        if os.environ.get('TREND_5M', '1') == '0':
            return r
        ok = _five_min(c, r['direction'])
        if ok is False:
            r['trend_ok'] = False
        elif ok:
            r['analysis'] += ' The 5-minute trend agrees.'
        return r

    te.evaluate = evaluate

    E = tr.TrendEngine2
    o_cap, o_send, o_init = E._caption, E._send, E.__init__

    def __init__(self, app):
        o_init(self, app)
        asyncio.ensure_future(_refresh(app.db))

    def _caption(self, name, res, entry_ts, payout):
        FEAT[name] = res.get('feat')
        return o_cap(self, name, res, entry_ts, payout)

    async def _send(self, caption, asset, direction, rows, name, pay):
        msgs = await o_send(self, caption, asset, direction, rows, name, pay)
        f = FEAT.get(name)
        if f:
            try:
                await _ensure(self.app.db)
                k = '%s|%d' % (asset, rows[-1]['t'] + 60 + tr.LEAD)
                await self.app.db.exec('INSERT INTO trend_feat(k,rsi,atrp,gap) VALUES(?,?,?,?)', k, f[0], f[1], f[2])
            except Exception:  # noqa
                pass
        return msgs

    E.__init__, E._caption, E._send = __init__, _caption, _send

    from telegram.ext import CommandHandler
    from .telegram_app import App
    ob = App.build

    def build(self):
        app = ob(self)
        app.add_handler(CommandHandler('analyze', self.analyze_cmd))
        return app

    App.analyze_cmd = analyze
    App.build = build
