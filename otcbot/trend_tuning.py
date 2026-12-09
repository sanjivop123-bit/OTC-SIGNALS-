'''Tuning for the TREND stream so more assets stay in every scan (timeouts were benching assets for 2 minutes),
plus a freshness fix for the payout engine. Env overrides still win: TREND_CONCURRENCY, TREND_MAX_DELAY_SEC, MAX_SIGNAL_DELAY_SEC.'''
import asyncio
import os
import time
from . import config
from . import market
from . import trend_engine as te
from . import trend_results as tr


class _Bench(dict):
    def __setitem__(self, k, v):
        super().__setitem__(k, v - 90)   # a timed-out asset sits out 30s instead of 120s


def apply():
    if 'TREND_CONCURRENCY' not in os.environ:
        te.CONC = 3          # fewer parallel requests -> fewer timeouts on the small Render instance
    if 'TREND_MAX_DELAY_SEC' not in os.environ:
        te.MAX_DELAY = 45    # entry is ~60s after the candle close, so the signal still arrives >=15s before entry
    if 'MAX_SIGNAL_DELAY_SEC' not in os.environ:
        config.MAX_SIGNAL_DELAY_SEC = 40   # payout engine: entry is ~60s away, so a scan up to 40s late still arrives before entry

    # Payout engine bug: feed.candles() accepted a 1M series whose newest candle was ONE candle old, then the engine
    # rejected it as 'stale/missing 1M data' without asking the broker. Require the newest closed candle so the
    # existing direct broker request (already in feed.candles) runs instead.
    orig_candles = market.QuotexFeed.candles

    async def candles(self, sym, tf, count, max_age_candles=1):
        if tf == 60:
            max_age_candles = 0
        return await orig_candles(self, sym, tf, count, max_age_candles)

    market.QuotexFeed.candles = candles

    E = tr.TrendEngine2
    orig_init, orig_fetch = E.__init__, E._fetch

    def __init__(self, app):
        orig_init(self, app)
        self.bad_until = _Bench()

    async def _fetch(self, sym, entry_ts):
        c = self.feed.client
        if str(self.last_reject.get(sym, '')).startswith('stale') and hasattr(c, '_request_candles'):
            # cached data was stale last scan: ask the broker directly, skip the slow cache attempt
            raw = await asyncio.wait_for(c._request_candles(sym, 60, 100, None), 8)
            rows = self.feed._rows(raw, 60, int(time.time()))
            return rows if rows and rows[-1]['t'] == entry_ts - 60 else []
        return await orig_fetch(self, sym, entry_ts)

    E.__init__ = __init__
    E._fetch = _fetch
