'''Builds 1M candles from Quotex live quote ticks (the broker history reply can lag several minutes behind).'''
import time

BOOK = {}   # symbol(lower) -> {minute_ts: [open, high, low, close, n_ticks, first_tick_offset_sec]}
LAST = {}   # symbol(lower) -> local time of the last tick


def on_quotes(data):
    try:
        if not isinstance(data, list):
            return
        now = time.time()
        for q in data:
            if isinstance(q, (list, tuple)) and len(q) >= 3 and isinstance(q[0], str):
                ts, px = float(q[1]), float(q[2])
                if ts > 1e11:
                    ts /= 1000.0
                sym = q[0].lower()
                m = int(ts // 60) * 60
                d = BOOK.setdefault(sym, {})
                b = d.get(m)
                if b is None:
                    d[m] = [px, px, px, px, 1, ts - m]
                    if len(d) > 400:
                        for k in sorted(d)[:-300]:
                            d.pop(k, None)
                else:
                    if px > b[1]:
                        b[1] = px
                    if px < b[2]:
                        b[2] = px
                    b[3] = px
                    b[4] += 1
                LAST[sym] = now
    except Exception:  # noqa
        pass


def tick_rows(sym, now):
    '''Closed 1M candles built from ticks (a minute we only joined half-way through is skipped).'''
    d = BOOK.get(str(sym).lower())
    if not d:
        return []
    out = []
    for m in sorted(d):
        b = d[m]
        if m + 60 <= now and b[4] >= 2 and b[5] <= 20:
            out.append({'t': m, 'o': b[0], 'h': b[1], 'l': b[2], 'c': b[3]})
    return out


def last_tick_age(sym):
    return time.time() - LAST.get(str(sym).lower(), 0)
