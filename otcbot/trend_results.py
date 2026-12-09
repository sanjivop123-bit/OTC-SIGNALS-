'''Entry lead time (signal arrives ~1 min BEFORE entry) for both streams, WIN/LOSS tracking for the TREND stream and /result.
ENTRY_LEAD_SEC=60 (default); set 0 to restore the old behaviour (entry = candle that just opened).'''
import asyncio
import logging
import os
import time
from . import config
from . import trend_engine as te
from .formatter import STATUS

log = logging.getLogger('trend_results')
NL = chr(10)
try:
    LEAD = max(0, min(120, int(os.getenv('ENTRY_LEAD_SEC', '60'))))
except ValueError:
    LEAD = 60

DDL = 'CREATE TABLE IF NOT EXISTS trend_signals(k TEXT PRIMARY KEY, asset TEXT, direction TEXT, score INT, created_ts BIGINT, entry_ts BIGINT, result TEXT)'


class TrendEngine2(te.TrendEngine):
    def __init__(self, app):
        super().__init__(app.feed, self._send, app.engine)
        self.app = app

    def _caption(self, name, res, entry_ts, payout):
        return super()._caption(name, res, entry_ts + LEAD, payout)

    async def _send(self, caption, asset, direction, rows, name, pay):
        entry = rows[-1]['t'] + 60 + LEAD
        msgs = await self.app.broadcast(caption, asset, direction, rows, name, pay)
        try:
            score = int(caption.split('Strength: ')[1].split('/')[0])
        except Exception:  # noqa
            score = 0
        k = '%s|%d' % (asset, entry)
        try:
            await self.app.db.exec('INSERT INTO trend_signals(k,asset,direction,score,created_ts,entry_ts) VALUES(?,?,?,?,?,?)',
                                   k, asset, direction, score, int(time.time()), entry)
        except Exception as ex:  # noqa
            log.warning('trend record failed: %s', type(ex).__name__)
        asyncio.create_task(self._track(k, asset, direction, entry, caption, msgs))
        return msgs

    async def _track(self, k, asset, direction, entry, caption, msgs):
        try:
            await asyncio.sleep(max(0, entry + config.EXPIRY_SEC + 4 - time.time()))
            out = None
            for _ in range(12):
                try:
                    out = await self.engine.settle(asset, direction, entry)
                except Exception:  # noqa
                    out = None
                if out:
                    break
                await asyncio.sleep(5)
            if not out:
                return
            res = out[2]
            await self.app.db.exec('UPDATE trend_signals SET result=? WHERE k=?', res, k)
            lines = caption.split(NL)
            txt = NL.join(lines[:-2] + ['📌 Result: ' + STATUS[res]] + lines[-2:])
            for chat_id, mid in msgs or []:
                await self.app.edit(chat_id, mid, txt)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa
            log.exception('trend tracker failed')


def _fmt(title, hours, rows, name):
    per = {}
    for r in rows:
        per.setdefault(r['asset'], [0, 0])[0 if r['result'] == 'WIN' else 1] += int(r['n'])
    w = sum(v[0] for v in per.values())
    l = sum(v[1] for v in per.values())
    if not per:
        return '📅 %s - last %d hours: no settled signals yet.' % (title, hours)
    tag = lambda a, b: 'Profit ✅' if a > b else ('Loss ❌' if b > a else 'Even ➖')
    lines = ['📅 %s - LAST %d HOURS %s' % (title, hours, tag(w, l)), '', 'Win: %d  |  Loss: %d  |  %.0f%%' % (w, l, 100.0 * w / (w + l)), '']
    for a, (x, y) in sorted(per.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:25]:
        lines.append('%s %s  Win: %d | Loss: %d' % (name(a), tag(x, y), x, y))
    return NL.join(lines)


async def result_cmd(self, u, c):
    try:
        hours = max(1, min(720, int(c.args[0]))) if c.args else 24
    except ValueError:
        hours = 24
    since = int(time.time()) - hours * 3600
    q = "SELECT asset, result, COUNT(*) AS n FROM %s WHERE created_ts>=? AND result IN ('WIN','LOSS') GROUP BY asset, result"
    t_rows = await self.db.fetch(q % 'trend_signals', since)
    m_rows = await self.db.fetch(q % 'signals', since)
    txt = _fmt('OTC TREND SIGNALS', hours, t_rows, self.feed.name) + NL + NL + _fmt('PAYOUT SIGNALS', hours, m_rows, self.feed.name)
    await u.message.reply_text(txt + NL + NL + '(estimated from market candles; your broker price can differ slightly)')


def install():
    from telegram.ext import CommandHandler
    from .engine import Engine
    from .telegram_app import App
    if getattr(App, '_trend2', False):
        return
    if LEAD > 0:
        orig_pub = Engine.publish

        async def publish(self, asset, d, price, entry_ts, rows=None):
            return await orig_pub(self, asset, d, price, entry_ts + LEAD, rows)

        Engine.publish = publish
    orig_init, orig_build = App.post_init, App.build

    async def post_init(self, application):
        await orig_init(self, application)
        try:
            await self.db.exec(DDL)
            self.trend = TrendEngine2(self)
            application.create_task(self.trend.run())
        except Exception as ex:  # noqa
            log.warning('trend stream not started: %s', ex)

    def build(self):
        app = orig_build(self)
        app.add_handler(CommandHandler('result', self.result_cmd))
        return app

    App.result_cmd = result_cmd
    App.post_init = post_init
    App.build = build
    App._trend2 = True
