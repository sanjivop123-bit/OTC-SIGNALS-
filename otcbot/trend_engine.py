'''SECOND, SEPARATE signal stream (indicators + trend, honesty-bot format, with candlestick chart).
Scans ALL open OTC assets on every closed 1M candle, any payout. The original payout-filtered engine is untouched.
Read-only: never places orders. Disable with TREND_ENABLED=0.'''
import asyncio
import logging
import os
import time
from . import config
from .formatter import tstr
from . import duel as _duel
from . import price_action as _pa

log = logging.getLogger('trend')
NL = chr(10)


def _i(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


ENABLED = os.getenv('TREND_ENABLED', '1') != '0'
MIN_SCORE = max(1, min(5, _i('TREND_MIN_SCORE', 4)))
try:
    ER_MIN = float(os.getenv('TREND_ER_MIN', '0.25'))   # min trend cleanliness (0 = off); a pure random walk is ~0.18
except ValueError:
    ER_MIN = 0.25
COOLDOWN = _i('TREND_COOLDOWN_SEC', 300)
MAX_DELAY = _i('TREND_MAX_DELAY_SEC', 35)
CONC = max(1, min(6, _i('TREND_CONCURRENCY', 4)))
OFFSET = _i('TREND_OFFSET_SEC', 6)
MAX_PER_SCAN = _i('TREND_MAX_PER_SCAN', 8)
MAX_ASSETS = max(1, _i('TREND_MAX_ASSETS', 8))  # top payout assets per scan
FETCH_TIMEOUT = max(5, _i('TREND_FETCH_TIMEOUT_SEC', 12))
HEADER = os.getenv('TREND_HEADER', 'OTC TREND SIGNALS')
TZ_LABEL = os.getenv('TZ_LABEL', 'IST')
DUEL_ON = os.getenv('DUEL_ENABLED', '1') != '0'   # bulls-vs-bears check (see duel.py)
PA_SHADOW = os.getenv('PA_SHADOW', '1') != '0'    # price-action engines: log + self-score only, nothing is sent (see price_action.py)
_PA = _pa.Shadow()


def _ema(values, n):
    if len(values) < n:
        return []
    k = 2 / (n + 1)
    out = [sum(values[:n]) / n]
    for v in values[n:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _rsi(values, n=14):
    if len(values) < n + 1:
        return None
    d = [b - a for a, b in zip(values, values[1:])]
    g = sum(max(x, 0) for x in d[:n]) / n
    lo = sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]:
        g = (g * (n - 1) + max(x, 0)) / n
        lo = (lo * (n - 1) + max(-x, 0)) / n
    if g == 0 and lo == 0:
        return 50.0
    return 100.0 if lo == 0 else 100 - 100 / (1 + g / lo)


def _macd_hist(values):
    fast, slow = _ema(values, 12), _ema(values, 26)
    if not slow:
        return None
    line = [f - s for f, s in zip(fast[len(fast) - len(slow):], slow)]
    sig = _ema(line, 9)
    return (line[-1] - sig[-1]) if sig else None


def evaluate(c):
    '''c: closed 1M candles oldest->newest. Score -5..+5 (+ = CALL) from EMA, price/EMA21, MACD, RSI, candle structure; EMA21 vs EMA50 = trend.'''
    closes = [x['c'] for x in c]
    if len(closes) < 60:
        return None
    price = closes[-1]
    e9, e21, e50 = _ema(closes, 9)[-1], _ema(closes, 21)[-1], _ema(closes, 50)[-1]
    r, h, hp = _rsi(closes), _macd_hist(closes), _macd_hist(closes[:-1])
    if r is None or h is None or hp is None or not price:
        return None
    atr = sum(x['h'] - x['l'] for x in c[-14:]) / 14
    flat = atr / price < 2e-5
    score, pro = 0, {1: [], -1: []}

    def add(v, text):
        nonlocal score
        score += v
        pro[v].append(text)

    add(1 if e9 > e21 else -1, 'EMA 9 is above EMA 21' if e9 > e21 else 'EMA 9 is below EMA 21')
    add(1 if price > e21 else -1, 'price is trading above the 21 EMA' if price > e21 else 'price is trading below the 21 EMA')
    if h > 0 and h > hp:
        add(1, 'MACD momentum is rising')
    elif h < 0 and h < hp:
        add(-1, 'MACD momentum is falling')
    if r >= 80:
        add(-1, 'RSI at %.0f is overbought' % r)
    elif r > 50:
        add(1, 'RSI at %.0f is in the bullish zone' % r)
    elif r <= 20:
        add(1, 'RSI at %.0f is oversold' % r)
    else:
        add(-1, 'RSI at %.0f is in the bearish zone' % r)
    last = c[-3:]
    if all(b['h'] > a['h'] and b['l'] > a['l'] for a, b in zip(last, last[1:])):
        add(1, 'recent candles make higher highs and higher lows')
    elif all(b['h'] < a['h'] and b['l'] < a['l'] for a, b in zip(last, last[1:])):
        add(-1, 'recent candles make lower highs and lower lows')
    side = 1 if score >= 0 else -1
    trend_ok = (e21 > e50) == (side == 1)
    # 5M confirmation built from the same 1M candles (no extra requests)
    mtf_ok, mtf_up = True, None
    buckets = {}
    for x in c:
        buckets.setdefault(x['t'] // 300, []).append(x)
    c5 = [v[-1]['c'] for _, v in sorted(buckets.items()) if len(v) == 5]
    if len(c5) >= 14:
        mtf_up = _ema(c5, 5)[-1] > _ema(c5, 13)[-1]
        mtf_ok = mtf_up == (side == 1)
    # trend cleanliness: efficiency ratio of the last 20 closes (1 = straight line, 0 = pure chop)
    seg = closes[-21:]
    path = sum(abs(b - a) for a, b in zip(seg, seg[1:]))
    er = abs(seg[-1] - seg[0]) / path if path else 0.0
    trending = er >= ER_MIN
    short = []
    if (e9 > e21) == (side == 1):
        short.append('EMA 9 above EMA 21' if side == 1 else 'EMA 9 below EMA 21')
    if h > 0 and h > hp and side == 1:
        short.append('MACD rising')
    elif h < 0 and h < hp and side == -1:
        short.append('MACD falling')
    short.append('RSI %.0f' % r)
    if (price > e21) == (side == 1):
        short.append('price above EMA 21' if side == 1 else 'price below EMA 21')
    if trend_ok:
        short.append('trend up' if side == 1 else 'trend down')
    parts = pro[side][:4]
    head = 'Short-term momentum looks bullish: ' if side == 1 else 'Short-term momentum looks bearish: '
    text = (head + ', '.join(parts) + '.') if parts else 'Indicators are mixed.'
    if trend_ok:
        text += ' The 21/50 EMA trend is aligned with the signal.'
    if mtf_up is not None:
        text += ' The 5M trend is ' + ('up' if mtf_up else 'down') + (', confirming it.' if mtf_ok else ', against it.')
        short.append('5M trend ' + ('up' if mtf_up else 'down'))
    if trending:
        text += ' The market is trending cleanly, not chopping.'
    return {'score': abs(score), 'direction': 'CALL' if side == 1 else 'PUT', 'flat': flat, 'trend_ok': trend_ok, 'analysis': text, 'short': ', '.join(short), 'mtf_ok': mtf_ok, 'trending': trending}


class TrendEngine:
    def __init__(self, feed, send, engine=None):
        self.feed, self.send, self.engine = feed, send, engine
        self.seen, self.last_sig, self.bad_until, self.last_reject = set(), {}, {}, {}
        self.scan_count = 0
        self.scores = {}
        self.sig_count = 0

    async def _fetch(self, sym, entry_ts):
        raw = await asyncio.wait_for(self.feed.client.get_candles(sym, 60, 100), FETCH_TIMEOUT)
        rows = self.feed._rows(raw, 60, int(time.time()))
        if (not rows or rows[-1]['t'] != entry_ts - 60) and hasattr(self.feed.client, '_request_candles'):
            raw = await asyncio.wait_for(self.feed.client._request_candles(sym, 60, 100, None), FETCH_TIMEOUT)
            rows = self.feed._rows(raw, 60, int(time.time()))
        if not rows or rows[-1]['t'] != entry_ts - 60:
            return []
        return rows

    def _caption(self, name, res, entry_ts, payout):
        bar = '━' * 22
        sig = '🟢 CALL' if res['direction'] == 'CALL' else '🔴 PUT'
        lines = ['🔷 ' + HEADER, bar, '📊 Asset: ' + name, '🕐 Entry Time: ' + tstr(entry_ts), '⏳ Expiry: 2 Minutes',
                 '🎯 Signal: ' + sig, '🧠 AI Analysis: ' + res.get('short', res['analysis'])]
        return NL.join(lines)

    async def scan(self, entry_ts):
        self.scan_count += 1
        now = time.time()
        assets = [a for a in self.feed.tradable() if self.bad_until.get(a, 0) < now]
        assets.sort(key=lambda a: self.feed.payout(a) or 0, reverse=True)
        assets = assets[:MAX_ASSETS]
        self.last_reject = {}
        sem = asyncio.Semaphore(CONC)
        sent = [0]

        async def one(a):
            async with sem:
                if time.time() - entry_ts > MAX_DELAY:
                    self.last_reject[a] = 'too late'
                    return
                try:
                    rows = await self._fetch(a, entry_ts)
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa
                    self.last_reject[a] = 'error ' + type(e).__name__
                    if isinstance(e, asyncio.TimeoutError):
                        self.bad_until[a] = time.time() + 120
                    return
            if not rows:
                self.last_reject[a] = 'stale/missing 1M data'
                return
            if PA_SHADOW:
                _PA.observe(a, rows, entry_ts)
            res = evaluate(rows)
            if not res:
                self.last_reject[a] = 'not enough data'
                return
            if res['flat']:
                self.last_reject[a] = 'flat market'
                return
            if res['score'] < MIN_SCORE:
                self.last_reject[a] = 'score %d/5 below %d' % (res['score'], MIN_SCORE)
                return
            if not res['trend_ok']:
                self.last_reject[a] = 'against 21/50 EMA trend'
                return
            if not res.get('mtf_ok', True):
                self.last_reject[a] = '5M trend opposes'
                return
            if not res.get('trending', True):
                self.last_reject[a] = 'choppy (no clean trend)'
                return
            if DUEL_ON:
                dv = _duel.duel(rows)
                if not dv or dv['side'] is None:
                    self.last_reject[a] = 'bulls and bears too close (%s)' % (dv['tag'] if dv else 'no data')
                    return
                if dv['side'] != res['direction']:
                    self.last_reject[a] = 'duel disagrees (%s)' % dv['tag']
                    return
                res['short'] = res['short'] + ', ' + dv['tag']
            key = (a, rows[-1]['t'])
            if key in self.seen or time.time() - self.last_sig.get(a, 0) < COOLDOWN:
                self.last_reject[a] = 'cooldown/duplicate'
                return
            if time.time() - (getattr(self.engine, 'last_sig', None) or {}).get(a, 0) < 120:
                self.last_reject[a] = 'main engine just signalled this asset'
                return
            if sent[0] >= MAX_PER_SCAN or time.time() - entry_ts > MAX_DELAY:
                self.last_reject[a] = 'cap/late'
                return
            self.scores[a] = res['score']
            self.seen.add(key)
            self.last_sig[a] = time.time()
            sent[0] += 1
            self.sig_count += 1
            self.last_reject[a] = 'signal'
            name, pay = self.feed.name(a), self.feed.payout(a)
            try:
                await self.send(self._caption(name, res, entry_ts, pay), a, res['direction'], rows[-70:], name, pay)
                log.info('Trend signal %s %s %d/5', a, res['direction'], res['score'])
            except Exception as ex:  # noqa
                log.warning('trend send failed: %s', type(ex).__name__)

        await asyncio.gather(*(one(a) for a in assets), return_exceptions=True)
        if len(self.seen) > 3000:
            self.seen = set(list(self.seen)[-1000:])
        log.info('trend scan #%d: %d assets, %d signals', self.scan_count, len(assets), sent[0])

    async def run(self):
        if not ENABLED:
            log.info('Trend stream disabled (TREND_ENABLED=0)')
            return
        log.info('Trend stream started: all open OTC assets, min score %d/5', MIN_SCORE)
        while True:
            nxt = (int(time.time() // 60) + 1) * 60
            await asyncio.sleep(max(0, nxt + OFFSET - time.time()))
            try:
                if getattr(self.engine, 'on', True) and self.feed.connected:
                    await asyncio.wait_for(self.scan(nxt), 50)
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                log.info('trend scan hit its deadline')
            except Exception:  # noqa
                log.exception('trend scan failed')


def install():
    '''Start the trend stream next to the original engine without changing it.'''
    from .telegram_app import App
    if getattr(App, '_trend_installed', False):
        return
    orig = App.post_init

    async def post_init(self, application):
        await orig(self, application)
        try:
            self.trend = TrendEngine(self.feed, self.broadcast, self.engine)
            application.create_task(self.trend.run())
        except Exception as ex:  # noqa
            log.warning('trend stream not started: %s', ex)

    App.post_init = post_init
    App._trend_installed = True
