'''Reliability layer for both engines (strategy / scoring / payout rules are NOT changed).
1. ONE shared 1M candle fetch per asset per minute (payout engine + trend stream reuse each other's result).
2. FRESHNESS FIX: Quotex's history reply can lag minutes behind. Candles = broker history + candles built from the
   live quote ticks (ticks.py) for the newest minutes.
3. A global limit on simultaneous Quotex requests (FEED_CONCURRENCY) -> no overload.
4. A timed-out asset sits out 30s. /twhy (admin) shows why the trend stream skipped assets.
Env knobs: FEED_CONCURRENCY, MAX_SCAN_ASSETS, TREND_CONCURRENCY, TREND_MAX_DELAY_SEC, MAX_SIGNAL_DELAY_SEC, TREND_REQUIRE_TREND=0.'''
import asyncio
import os
import time
from . import config
from . import market
from . import ticks
from . import trend_engine as te
from . import trend_results as tr

STAT = {'ok': 0, 'stale': 0, 'err': 0}


class _Bench(dict):
    def __init__(self, cut):
        super().__init__()
        self.cut = cut

    def __setitem__(self, k, v):
        super().__setitem__(k, v - self.cut)


def _hook(client):
    if client is not None and not getattr(client, '_tick_hooked', False):
        client.add_event_callback('quote_stream', ticks.on_quotes)
        client._tick_hooked = True


def apply():
    env = os.environ
    if 'TREND_CONCURRENCY' not in env:
        te.CONC = 3
    if 'TREND_MAX_DELAY_SEC' not in env:
        te.MAX_DELAY = 45
    if 'MAX_SIGNAL_DELAY_SEC' not in env:
        config.MAX_SIGNAL_DELAY_SEC = 40
    env.setdefault('MAX_SCAN_ASSETS', '20')

    F = market.QuotexFeed
    orig_candles = F.candles
    orig_fh = F.fresh_history
    state = {}
    cache, flight = {}, {}

    def gate():
        if 'g' not in state:
            try:
                n = max(1, min(8, int(env.get('FEED_CONCURRENCY', '8'))))
            except ValueError:
                n = 8
            state['g'] = asyncio.Semaphore(n)
        return state['g']

    def build(self, sym):
        c = self.client
        store = getattr(c, '_fast_store', None)
        raw = store.get_tail(sym, 60, 200) if store is not None else []
        now = int(time.time())
        hist = self._rows(raw, 60, now)
        last = hist[-1]['t'] if hist else 0
        return (hist + [r for r in ticks.tick_rows(sym, now) if r['t'] > last])[-200:]

    async def fresh_1m(self, sym):
        c = self.client
        _hook(c)
        need = (int(time.time()) // 60) * 60 - 60       # start of the newest CLOSED candle
        try:
            rows = build(self, sym)
            if len(rows) < 70 or ticks.last_tick_age(sym) > 90:
                try:
                    await asyncio.wait_for(c._request_candles(sym, 60, 120, None), 6)   # follow asset + history
                except Exception:  # noqa
                    pass
                rows = build(self, sym)
            for _ in range(4):
                if len(rows) >= 60 and rows[-1]['t'] >= need:
                    STAT['ok'] += 1
                    return rows
                await asyncio.sleep(0.5)
                rows = build(self, sym)
        except Exception:  # noqa
            STAT['err'] += 1
            return []
        STAT['stale'] += 1
        return []

    async def candles(self, sym, tf, count, max_age_candles=1):
        if tf != 60:
            async with gate():
                return await asyncio.wait_for(orig_candles(self, sym, tf, count, max_age_candles), 25)
        bucket = int(time.time()) // 60
        hit = cache.get(sym)
        if hit and hit[0] == bucket and hit[1]:
            return hit[1][-count:]
        key = (sym, bucket)
        task = flight.get(key)
        if task is None:
            async def go():
                async with gate():
                    rows = await asyncio.wait_for(fresh_1m(self, sym), 16)
                if rows:
                    cache[sym] = (bucket, rows)
                return rows

            task = asyncio.ensure_future(go())
            flight[key] = task
            task.add_done_callback(lambda _t, k=key: (flight.pop(k, None), _t.cancelled() or _t.exception()))
        rows = await asyncio.shield(task)
        return rows[-count:] if rows else []

    async def fresh_history(self, sym, tf, count):
        rows = await orig_fh(self, sym, tf, count)
        if tf == 60:   # results tracking: add the newest minutes from live ticks
            last = rows[-1]['t'] if rows else 0
            rows = rows + [r for r in ticks.tick_rows(sym, int(time.time())) if r['t'] > last]
        return rows

    F.candles = candles
    F.fresh_history = fresh_history

    async def warm(feed):
        '''Follow every open asset so the broker streams its ticks; keeps the tick candles flowing.'''
        while True:
            try:
                c = feed.client
                if c is not None:
                    _hook(c)
                    for a in feed.tradable():
                        if ticks.last_tick_age(a) > 120:
                            async with gate():
                                await asyncio.wait_for(c._request_candles(a, 60, 120, None), 8)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa
                pass
            await asyncio.sleep(10)

    from .engine import Engine
    eng_init = Engine.__init__

    def e_init(self, *a, **k):
        eng_init(self, *a, **k)
        self.bad_until = _Bench(150)

    Engine.__init__ = e_init

    E = tr.TrendEngine2
    t_init = E.__init__

    def __init__(self, app):
        t_init(self, app)
        self.bad_until = _Bench(90)
        asyncio.ensure_future(warm(self.feed))

    async def _fetch(self, sym, entry_ts):
        rows = await self.feed.candles(sym, 60, 100)
        return rows if rows and rows[-1]['t'] == entry_ts - 60 else []

    E.__init__ = __init__
    E._fetch = _fetch

    orig_eval = te.evaluate

    def evaluate(c):
        r = orig_eval(c)
        if r and env.get('TREND_REQUIRE_TREND', '1') == '0':
            r['trend_ok'] = True
        return r

    te.evaluate = evaluate

    from telegram.ext import CommandHandler
    from .telegram_app import App

    async def twhy(self, u, c):
        if not self.is_admin(u.effective_user.id):
            return
        t = getattr(self, 'trend', None)
        if not t:
            return await u.message.reply_text('Trend stream is not running.')
        counts = {}
        for v in t.last_reject.values():
            counts[str(v)] = counts.get(str(v), 0) + 1
        lines = ['Trend scans: %d | signals sent: %d | assets seen: %d' % (t.scan_count, t.sig_count, len(t.last_reject))]
        lines += ['%s: %d' % kv for kv in sorted(counts.items(), key=lambda kv: -kv[1])]
        lines.append('fresh 1M fetch: ok=%d stale=%d err=%d' % (STAT['ok'], STAT['stale'], STAT['err']))
        fresh = sum(1 for s in ticks.LAST if time.time() - ticks.LAST[s] < 30)
        lines.append('live tick assets: %d (streaming now: %d)' % (len(ticks.LAST), fresh))
        await u.message.reply_text(chr(10).join(lines))

    orig_build = App.build

    def build_app(self):
        app = orig_build(self)
        app.add_handler(CommandHandler('twhy', self.twhy))
        return app

    App.twhy = twhy
    App.build = build_app
