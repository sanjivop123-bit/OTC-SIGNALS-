'''/probe (admin): why trend/payout scans skip assets, and a live 1M candle test on the 3 best-payout assets.'''
import asyncio
import time

NL = chr(10)


async def probe_cmd(self, u, c):
    if not self.is_admin(u.effective_user.id):
        return
    f = self.feed
    now = time.time()
    short = lambda s: s.replace('_otc', '')
    lines = ['tradable=%d connected=%s last_error=%s' % (len(f.tradable()), f.connected, f.last_error or '-')]
    for label, obj in (('trend', getattr(self, 'trend', None)), ('payout', getattr(self, 'engine', None))):
        bu = getattr(obj, 'bad_until', None)
        if bu is None:
            continue
        b = sorted(((a, int(v - now)) for a, v in bu.items() if v > now), key=lambda x: -x[1])
        lines.append('%s benched=%d: %s' % (label, len(b), ', '.join('%s %ds' % (short(a), s) for a, s in b[:10]) or '-'))
    tr = getattr(self, 'trend', None)
    if tr:
        lines.append('trend scans=%d signals=%d seen=%d' % (tr.scan_count, tr.sig_count, len(tr.last_reject)))
    lines.append('PROBE 1M candles:')
    for s in sorted(f.tradable(), key=lambda x: -(f.payout(x) or 0))[:3]:
        for label, make in (('cache', lambda s=s: f.client.get_candles(s, 60, 5)),
                            ('direct', lambda s=s: f.client._request_candles(s, 60, 5, None))):
            t0 = time.time()
            try:
                raw = await asyncio.wait_for(make(), 10)
                rows = f._rows(raw, 60, int(time.time()))
                age = int(time.time() - (rows[-1]['t'] + 60)) if rows else -1
                lines.append('%s %s: %d rows, last closed candle %ss ago, %.1fs' % (short(s), label, len(rows), age, time.time() - t0))
            except Exception as e:  # noqa
                lines.append('%s %s: %s %.1fs' % (short(s), label, type(e).__name__, time.time() - t0))
    await u.message.reply_text(NL.join(lines)[:4000])


def apply():
    from telegram.ext import CommandHandler
    from .telegram_app import App
    ob = App.build

    def build(self):
        app = ob(self)
        app.add_handler(CommandHandler('probe', self.probe_cmd))
        return app

    App.probe_cmd = probe_cmd
    App.build = build
