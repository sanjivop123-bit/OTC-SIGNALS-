'''Reliability layer for both engines (strategy / scoring / payout rules are NOT changed).
1. ONE shared 1M candle fetch per asset per minute (payout engine + trend stream reuse each other's result).
2. FRESHNESS FIX: Quotex's first history reply is an old chunk; the fresh candles are merged into the library's candle
   store a moment later. We trigger the request, then read the store until the newest CLOSED candle is there.
3. A global limit on simultaneous Quotex requests (FEED_CONCURRENCY) -> no overload.
4. A timed-out asset sits out 30s. /twhy (admin) shows why the trend stream skipped assets.
Env knobs: FEED_CONCURRENCY, MAX_SCAN_ASSETS, TREND_CONCURRENCY, TREND_MAX_DELAY_SEC, MAX_SIGNAL_DELAY_SEC, TREND_REQUIRE_TREND=0.'''
import asyncio
import os
import time
from . import config
from . import market
from . import trend_engine as te
from . import trend_results as tr

STAT = {'ok': 0, 'stale': 0, 'err': 0}


class _Bench(dict):
    def __init__(self, cut):
        super().__init__()
        self.cut = cut

    def __setitem__(self, k, v):
        super().__setitem__(k, v - self.cut)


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

    async def fresh_1m(self, sym):
        c = self.client
        need = (int(time.time()) // 60) * 60 - 60       # start of the newest CLOSED candle
        rows = []
        try:
            try:
                await asyncio.wait_for(c._request_candles(sym, 60, 120, None), 6)   # triggers follow + history
            except Exception:  # noqa
                pass
            for _ in range(10):                                                     # fresh packets merge into the store
                store = getattr(c, '_fast_store', None)
                raw = store.get_tail(sym, 60, 200) if store is not None else []
                rows = self._rows(raw, 60, int(time.time()))
                if rows and rows[-1]['t'] >= need:
                    STAT['ok'] += 1
                    return rows
                await asyncio.sleep(0.5)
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

    F.candles = candles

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
        await u.message.reply_text(chr(10).join(lines))

    orig_build = App.build

    def build(self):
        app = orig_build(self)
        app.add_handler(CommandHandler('twhy', self.twhy))
        return app

    App.twhy = twhy
    App.build = build
