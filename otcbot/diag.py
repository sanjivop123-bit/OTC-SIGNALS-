'''/assets (admin): shows how many OTC assets Quotex reports open/closed and probes live candles for a few of them.'''
import asyncio
import time

NL = chr(10)


async def assets_cmd(self, u, c):
    if not self.is_admin(u.effective_user.id):
        return
    f = self.feed
    a = dict(f.assets)
    opn = sorted(s for s, i in a.items() if i['open'])
    closed = sorted(s for s, i in a.items() if not i['open'])
    short = lambda s: s.replace('_otc', '')
    lines = ['connected=%s | total_otc=%d | open=%d | tradable=%d | list_age=%ds' % (
        f.connected, len(a), len(opn), len(f.tradable()), int(time.time() - (getattr(f, 'assets_ts', 0) or 0))),
        'last_error=%s' % (f.last_error or '-'),
        'OPEN: ' + (', '.join('%s %d%%' % (short(s), int(a[s]['payout'])) for s in opn) or '-'),
        'CLOSED: ' + (', '.join(short(s) for s in closed) or '-'), 'PROBE (1M candles):']
    picks = opn[:3] + closed[:2]
    for s in picks:
        t0 = time.time()
        try:
            raw = await asyncio.wait_for(f.client.get_candles(s, 60, 5), 10)
            rows = f._rows(raw, 60, int(time.time()))
            age = int(time.time() - (rows[-1]['t'] + 60)) if rows else -1
            lines.append('%s (%s): %d rows, newest closed candle %ss ago, %.1fs' % (short(s), 'open' if a[s]['open'] else 'closed', len(rows), age, time.time() - t0))
        except Exception as e:  # noqa
            lines.append('%s: %s after %.1fs' % (short(s), type(e).__name__, time.time() - t0))
    await u.message.reply_text(NL.join(lines)[:4000])


def apply():
    from telegram.ext import CommandHandler
    from .telegram_app import App
    ob = App.build

    def build(self):
        app = ob(self)
        app.add_handler(CommandHandler('assets', self.assets_cmd))
        return app

    App.assets_cmd = assets_cmd
    App.build = build
