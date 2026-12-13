'''Live tick -> 1M candle layer.
Why: asking Quotex for candle history one asset at a time takes ~10s per request (TimeoutError / "too late").
Fix: follow every open OTC asset once, build 1M candles locally from the live quote stream, and only ask the broker
for history in the background (warm-up / gap repair). Scans then read candles from memory (instant, no timeouts).
Safe fallback: an asset without live ticks keeps using the old request path. Disable with TICKFEED=0.'''
import asyncio
import logging
import os
import time
from .market import ohlc_row

log = logging.getLogger('tickfeed')


def _i(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


ENABLED = os.getenv('TICKFEED', '1') != '0'
MIN_BARS = max(30, _i('TICK_MIN_BARS', 60))
KEEP = 400
HIST_COUNT = 200
LIVE_SEC = 20
WARM_CONC = max(1, min(4, _i('TICK_WARM_CONC', 3)))
WARM_BATCH = 4


class Store:
    def __init__(self):
        self.ticks, self.born, self.last, self.hist = {}, {}, {}, {}
        self.n = 0

    def add(self, sym, ts, price, now):
        if not price > 0:
            return
        if abs(ts - now) > 5:
            ts = now
        t = int(ts) // 60 * 60
        if now - self.last.get(sym, 0) > LIVE_SEC:
            self.born[sym] = t        # unbroken run (re)starts here: this first bucket is partial, never trusted
        self.last[sym] = now
        d = self.ticks.setdefault(sym, {})
        b = d.get(t)
        if b is None:
            d[t] = [price, price, price, price]
            if len(d) > KEEP:
                for k in sorted(d)[:len(d) - KEEP]:
                    del d[k]
        else:
            if price > b[1]:
                b[1] = price
            if price < b[2]:
                b[2] = price
            b[3] = price
        self.n += 1

    def merge(self, sym, rows):
        d = self.hist.setdefault(sym, {})
        for r in rows:
            d[r['t']] = [r['o'], r['h'], r['l'], r['c']]
        if len(d) > KEEP:
            for k in sorted(d)[:len(d) - KEEP]:
                del d[k]

    def live(self, sym, now):
        return now - self.last.get(sym, 0) <= LIVE_SEC

    def closed(self, sym, now):
        '''Newest unbroken run of CLOSED 1M candles (broker history wins over tick-built bars).'''
        cut = int(now) // 60 * 60
        m = {}
        born = self.born.get(sym)
        if born is not None:
            for t, v in self.ticks.get(sym, {}).items():
                if born < t < cut:
                    m[t] = v
        for t, v in self.hist.get(sym, {}).items():
            if t < cut:
                m[t] = v
        tail = []
        for t in sorted(m, reverse=True):
            if tail and tail[-1] - t != 60:
                break
            tail.append(t)
        tail.reverse()
        return [{'t': t, 'o': m[t][0], 'h': m[t][1], 'l': m[t][2], 'c': m[t][3]} for t in tail]

    def ok(self, sym, now):
        rows = self.closed(sym, now)
        return len(rows) >= MIN_BARS and rows[-1]['t'] >= int(now) // 60 * 60 - 120

    def healthy(self, now):
        n = len(self.last)
        return n >= 5 and sum(1 for s in self.last if self.live(s, now)) * 2 >= n


ST = Store()


async def _send(client, msg):
    km = getattr(client, '_keep_alive_manager', None)
    if getattr(client, '_is_persistent', False) and km:
        await km.send_message(msg)
    else:
        await client._websocket.send_message(msg)


def _rows(raw, now):
    out = {}
    for c in raw or []:
        try:
            t = int(c.timestamp.timestamp())
            if t + 60 <= now:
                out[t] = ohlc_row(t, c)
        except Exception:  # noqa
            continue
    return [out[k] for k in sorted(out)]


async def _maintain(feed):
    from . import trend_engine as te
    followed, retry, cid, last_log = {}, {}, None, 0.0
    sem = asyncio.Semaphore(WARM_CONC)

    async def warm_one(sym):
        async with sem:
            retry[sym] = time.time() + 10
            try:
                raw = await asyncio.wait_for(feed.client._request_candles(sym, 60, HIST_COUNT, None), 20)
                rows = _rows(raw, int(time.time()))
                if rows:
                    ST.merge(sym, rows)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa
                pass

    while True:
        try:
            if feed.connected and feed.client is not None:
                if id(feed.client) != cid:
                    cid = id(feed.client)
                    followed.clear()
                now = time.time()
                syms = feed.tradable()
                for s in syms:
                    if now - followed.get(s, 0) > 90:
                        try:
                            await _send(feed.client, '42["instruments/follow","%s"]' % s)
                        except Exception:  # noqa
                            break
                        followed[s] = now
                        await asyncio.sleep(0.05)
                now = time.time()
                need = [s for s in syms if not ST.ok(s, now) and retry.get(s, 0) < now]
                need.sort(key=lambda s: -(feed.payout(s) or 0))   # after a reconnect, warm high-payout assets first
                if need:
                    await asyncio.gather(*(warm_one(s) for s in need[:WARM_BATCH]), return_exceptions=True)
                now = time.time()
                if 'TREND_MAX_ASSETS' not in os.environ:
                    te.MAX_ASSETS = 60 if ST.healthy(now) else 8
                if now - last_log > 60:
                    last_log = now
                    log.info('tickfeed: live %d/%d assets, ready %d, ticks %d', sum(1 for s in syms if ST.live(s, now)),
                             len(syms), sum(1 for s in syms if ST.ok(s, now)), ST.n)
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa
            log.warning('tickfeed maintain error: %s', type(ex).__name__)
        await asyncio.sleep(3)


def _ensure(feed):
    t = getattr(feed, '_tick_task', None)
    if t is None or t.done():
        feed._tick_task = asyncio.ensure_future(_maintain(feed))


def apply():
    if not ENABLED:
        return
    from . import market
    try:
        from api_quotex import AsyncQuotexClient
    except Exception as ex:  # noqa
        log.warning('tickfeed off (api_quotex import failed): %s', ex)
        return
    if getattr(AsyncQuotexClient, '_tick_patched', False):
        return
    orig_q = AsyncQuotexClient._on_quote_stream

    async def _on_quote_stream(self, data):
        try:
            if isinstance(data, (list, tuple)):
                now = time.time()
                for q in data:
                    if isinstance(q, (list, tuple)) and len(q) >= 3 and isinstance(q[0], str):
                        ts = float(q[1])
                        if ts > 1e11:
                            ts /= 1000.0
                        ST.add(q[0].replace('_OTC', '_otc'), ts, float(q[2]), now)
        except Exception:  # noqa
            pass
        return await orig_q(self, data)

    AsyncQuotexClient._on_quote_stream = _on_quote_stream
    AsyncQuotexClient._tick_patched = True

    F = market.QuotexFeed
    prev = F.candles
    orig_refresh = F.refresh_assets

    async def refresh_assets(self, force=False):
        r = await orig_refresh(self, force)
        _ensure(self)
        return r

    async def candles(self, sym, tf, count, max_age_candles=1):
        _ensure(self)
        if tf == 60:
            now = time.time()
            if ST.live(sym, now):
                rows = ST.closed(sym, now)
                if len(rows) >= MIN_BARS and rows[-1]['t'] >= int(now) // 60 * 60 - 60 - 60 * max_age_candles:
                    self.last_ok = now
                    return rows[-count:]
            if ST.healthy(now):
                return []     # stream is healthy: never block a scan on a slow broker request
        return await prev(self, sym, tf, count, max_age_candles)

    F.refresh_assets = refresh_assets
    F.candles = candles
    try:
        apply_settle()
    except Exception as ex:  # noqa
        log.warning('settle layer not installed: %s', ex)
    log.info('tickfeed installed')


def _verdict(e, x, direction):
    if abs(x - e) <= 1e-9 * max(1.0, abs(e)):
        return e, x, 'DRAW'
    return e, x, ('WIN' if ((x > e) == (direction == 'CALL')) else 'LOSS')


async def _resolve_loop(tr_engine):
    """Settle trend signals that never got a result (tracker lost on restart / slow broker). Never edits Telegram."""
    tried = {}
    while True:
        await asyncio.sleep(90)
        try:
            feed, app = tr_engine.feed, tr_engine.app
            if not feed.connected:
                continue
            now = int(time.time())
            rows = await app.db.fetch('SELECT k, asset, direction, entry_ts FROM trend_signals WHERE result IS NULL AND entry_ts < ? ORDER BY entry_ts DESC LIMIT 600', now - 300)
            per = {}
            for r in rows:
                per.setdefault(r['asset'], []).append(r)
            done = 0
            for asset, items in per.items():
                if time.time() - tried.get(asset, 0) < 600:
                    continue
                if done >= 5:
                    break
                tried[asset] = time.time()
                done += 1
                try:
                    hist = await feed.fresh_history(asset, 60, 600)
                except Exception:  # noqa
                    continue
                by_t = {h['t']: h for h in hist}
                n = 0
                for r in items:
                    a, b = by_t.get(r['entry_ts']), by_t.get(r['entry_ts'] + 60)
                    if a and b:
                        res = _verdict(a['o'], b['c'], r['direction'])[2]
                        await app.db.exec('UPDATE trend_signals SET result=? WHERE k=?', res, r['k'])
                        n += 1
                if n:
                    log.info('tickfeed: settled %d old trend signals for %s', n, asset)
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa
            log.warning('resolve loop error: %s', type(ex).__name__)


def apply_settle():
    from .engine import Engine
    orig_settle = Engine.settle

    async def settle(self, asset, direction, entry_ts, count=30):
        by_t = {r['t']: r for r in ST.closed(asset, time.time())}
        a, b = by_t.get(entry_ts), by_t.get(entry_ts + 60)
        if a and b:
            return _verdict(a['o'], b['c'], direction)
        return await orig_settle(self, asset, direction, entry_ts, count)

    Engine.settle = settle
    try:
        from . import trend_results as tr
        orig_run = tr.TrendEngine2.run

        async def run(self):
            asyncio.ensure_future(_resolve_loop(self))
            return await orig_run(self)

        tr.TrendEngine2.run = run
    except Exception as ex:  # noqa
        log.warning('resolve loop not installed: %s', ex)
