'''/result layout: overall header, total Win/Loss, then each stream with its assets. No footer text.'''
import time
from . import trend_results as tr

NL = chr(10)


def _tag(a, b):
    return 'Profit ✅' if a > b else ('Loss ❌' if b > a else 'Even ➖')


def _per(rows):
    per = {}
    for r in rows:
        per.setdefault(r['asset'], [0, 0])[0 if r['result'] == 'WIN' else 1] += int(r['n'])
    return per


def _section(title, per, name):
    lines = [title] if title else []
    if not per:
        lines.append('No settled signals yet')
        return NL.join(lines)
    for a, (x, y) in sorted(per.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:25]:
        lines.append('%s %s  Win: %d | Loss: %d' % (name(a), _tag(x, y), x, y))
    return NL.join(lines)


async def result_cmd(self, u, c):
    try:
        hours = max(1, min(720, int(c.args[0]))) if c.args else 24
    except ValueError:
        hours = 24
    since = int(time.time()) - hours * 3600
    q = "SELECT asset, result, COUNT(*) AS n FROM %s WHERE created_ts>=? AND result IN ('WIN','LOSS') GROUP BY asset, result"
    trend = _per(await self.db.fetch(q % 'trend_signals', since))
    main = _per(await self.db.fetch(q % 'signals', since))
    w = sum(v[0] for p in (trend, main) for v in p.values())
    l = sum(v[1] for p in (trend, main) for v in p.values())
    head = '📅 LAST %d HOURS %s' % (hours, _tag(w, l) if (w or l) else '')
    total = 'Win: %d  |  Loss: %d' % (w, l) + ('  |  %.0f%%' % (100.0 * w / (w + l)) if (w + l) else '')
    allp = {}   # one combined list: no separate streams
    for p in (trend, main):
        for a, (x, y) in p.items():
            v = allp.setdefault(a, [0, 0])
            v[0] += x
            v[1] += y
    txt = NL.join([head.strip(), '', total, '', _section(None, allp, self.feed.name)])
    await u.message.reply_text(txt)


def apply():
    tr.result_cmd = result_cmd
