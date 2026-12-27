"""Scanner + publisher + 2-minute result tracker. Prediction and broker settlement are separate concepts:
RESULT here = price comparison on candle data (entry open vs expiry close), not a broker statement."""
import asyncio
import datetime as dt
import logging
import time
import json
import os
from . import ai_engine, brain, candles, confirm, config, duel, formatter, learn, pa_signal

log = logging.getLogger("engine")


class Engine:
    def __init__(self, feed, db, send, edit, notify_admin):
        self.feed, self.db = feed, db
        self.send, self.edit, self.notify_admin = send, edit, notify_admin
        self.on = True
        self.enabled = set()          # admin-enabled assets (empty = all tradable)
        self.seen = set()
        self.last_sig = {}
        self.watch = {}               # asset -> setup waiting (silently) for its confirmation candle
        self.loss_until = {}         # asset -> time until which it is not analysed (after its own loss)
        self.paused_day = None
        self.last_scan = 0.0
        self.last_reject = {}
        self.bad_scans = 0            # consecutive scans where (almost) no asset delivered data
        self.scan_count = 0
        self.sig_count = 0
        self.bad_until = {}           # assets that timed out -> skipped briefly so healthy assets get scanned
        self.good_seen = False        # at least one healthy scan since the last (re)connect
        self.master = pa_signal.new_master()   # price-action Master Signal Engine (no indicators)

    async def load(self):
        v = await self.db.get_setting("enabled_assets", "")
        self.enabled = {x for x in v.split(",") if x}
        self.on = (await self.db.get_setting("engine_on", "1")) == "1"

    async def save(self):
        await self.db.set_setting("enabled_assets", ",".join(sorted(self.enabled)))
        await self.db.set_setting("engine_on", "1" if self.on else "0")

    def min_score(self):
        return config.PA_MIN_SCORE

    def cooldown(self):
        return config.COOLDOWN_SEC

    async def run(self):
        while True:
            nxt = (int(time.time() // 60) + 1) * 60
            await asyncio.sleep(max(0, nxt + 2 - time.time()))   # 2s after the 1M candle closed
            try:
                if nxt % 120 == 0 and self.on and self.feed.connected:   # M2: scan when a 2M candle closes
                    await self.scan(nxt)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa
                log.exception("scan failed")
                await self.notify_admin("scan", f"{type(e).__name__}: {e}")

    async def scan(self, entry_ts: int):
        today = dt.datetime.utcnow().date()
        if self.paused_day == today:
            return
        self.last_scan = time.time()
        self.scan_count += 1
        assets = [a for a in self.feed.tradable() if not self.enabled or a in self.enabled]
        # Payout is rejected anyway, so do not download candles for assets below MIN_PAYOUT.
        # Fetching all ~40 assets every minute overloads the small Render instance (timeouts / stale data).
        pay = lambda a: self.feed.payout(a) or 0
        eligible = [a for a in assets if pay(a) >= config.MIN_PAYOUT and self.bad_until.get(a, 0) < time.time()
                    and self.loss_until.get(a, 0) <= time.time()]
        for a in assets:
            if a not in eligible and pay(a) < config.MIN_PAYOUT:
                self.last_reject[a] = f"payout {pay(a):.0f}% below minimum {config.MIN_PAYOUT}"
        assets = sorted(eligible, key=pay, reverse=True)[:int(__import__("os").environ.get("MAX_SCAN_ASSETS", "12"))]
        self.watch = {a: w for a, w in self.watch.items() if w[0].candle_t == entry_ts - 240}   # only the previous 2M candle's setups
        self.watch = {a: w for a, w in self.watch.items() if self.loss_until.get(a, 0) <= time.time()}
        assets += [a for a in self.watch if a not in assets and pay(a) >= config.MIN_PAYOUT]
        sem = asyncio.Semaphore(config.CONCURRENCY)
        cands = []

        async def one(a):
            async with sem:
                try:
                    res = await asyncio.gather(self.feed.candles(a, 60, 200), self.feed.candles(a, 300, 120, max_age_candles=2),
                                               return_exceptions=True)
                    for x in res:
                        if isinstance(x, BaseException):
                            raise x
                    c1, c5 = res
                    c1m = c1   # closed 1M candles for the bull-vs-bear duel
                    c5 = pa_signal.best_htf(c1, c5)
                    if not c1 or c1[-1]["t"] != entry_ts - 60:
                        self.last_reject[a] = "stale/missing 1M data"
                        return
                    if not c5:
                        self.last_reject[a] = "stale/missing HTF data"
                        return
                    pairs = {}   # analysis runs on 2M candles built from complete 1M pairs
                    for r in c1:
                        pairs.setdefault(r["t"] // 120 * 120, []).append(r)
                    c1 = [{"t": t, "o": p[0]["o"], "h": max(x["h"] for x in p), "l": min(x["l"] for x in p),
                           "c": p[-1]["c"]} for t, p in sorted(pairs.items()) if len(p) == 2]
                    if not c1 or c1[-1]["t"] != entry_ts - 120:
                        self.last_reject[a] = "stale/missing 1M data"
                        return
                    self.master.cfg.entry_tf_seconds = 120
                    self.master.cfg.min_score = self.min_score()
                    w = self.watch.pop(a, None)
                    if w:   # second candle: confirm, then the signal goes out one minute before entry
                        d, trigger_close = w
                        if confirm.confirmed(self.master, a, d.direction, trigger_close, c1, c5,
                                             dt.datetime.now(dt.timezone.utc), d.strong_solo):
                            ok, why, note = candles.check(c1, d.direction, "reversal" in d.passed)
                            if not ok:
                                self.last_reject[a] = why
                                return
                            d.pa_note = note
                            d.candle_t, d.entry_ts = c1[-1]["t"], entry_ts + 60
                            cands.append((a, d, c1[-1]["c"], c1[-70:], c5[-30:]))
                            self.last_reject[a] = "signal"
                            return
                        log.info("Setup %s %s not confirmed (%s) - nothing sent", a, d.direction, getattr(confirm, "last_reason", "?"))
                    d = pa_signal.analyse(self.master, a, c1, c5, self.feed.payout(a))
                    self.last_reject[a] = (d.reject or "waiting for confirmation candle")[:160]
                    if d.direction != "WAIT":
                        self.watch[a] = (d, c1[-1]["c"])
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa
                    self.last_reject[a] = f"error {type(e).__name__}"
                    if isinstance(e, asyncio.TimeoutError):
                        self.bad_until[a] = time.time() + float(__import__("os").getenv("TIMEOUT_COOLDOWN", "180"))
        await asyncio.gather(*(one(a) for a in assets))
        try:   # one readable line per scan: how many assets were checked and why they had no signal
            from collections import Counter
            cnt = Counter(str(self.last_reject.get(a, "?")).split(";")[0][:60] for a in assets)
            log.info("Scan #%s: %d assets, %d with setup | %s", self.scan_count, len(assets), len(cands),
                     "; ".join(f"{n}x {k}" for k, n in cnt.most_common(5)))
        except Exception:  # noqa
            pass
        bad = sum(1 for a in assets if str(self.last_reject.get(a, "")).startswith(("stale/missing 1M", "error")))
        if assets and bad >= 0.8 * len(assets):
            self.bad_scans += 1
            if self.bad_scans >= (6 if self.good_seen else 15):   # websocket says "connected" but delivers no data -> reconnect
                log.warning("Feed delivers no data (%d/%d assets) - forcing reconnect", bad, len(assets))
                self.bad_scans, self.good_seen = 0, False
                self.feed.set_ssid(self.feed.ssid)
                return
        else:
            self.bad_scans, self.good_seen = 0, True
        cands.sort(key=lambda x: x[1].score, reverse=True)
        sent = 0
        for a, d, price, rows, htf in cands:
            if sent >= config.MAX_SIGNALS_PER_SCAN or self.paused_day == today:
                break
            key = (a, d.candle_t)
            if key in self.seen or time.time() - self.last_sig.get(a, 0) < self.cooldown():
                await learn.rec(self.db, a, d, "cooldown", self.feed.payout(a))
                continue
            bmode = brain.mode()                 # Python brain (price action, free): vetoes chasing / walls / rejection before the AI is asked
            if bmode != "off":
                bok, bwhy = brain.judge(d.direction, rows, "reversal" in d.passed)
                log.info("Brain %s %s [%s]: %s - %s", a, d.direction, bmode, "OK" if bok else "VETO", bwhy)
                if not bok and bmode == "filter":
                    self.last_reject[a] = bwhy
                    await learn.rec(self.db, a, d, "brain_no", self.feed.payout(a))
                    continue
            agreed = await ai_engine.agrees(
                d.direction, rows, htf,
                "%s, direction %s. Confirmed by the next candle. Highs/lows: %s." % (
                    "TREND REVERSAL" if "reversal" in d.passed else "TREND WITH MOMENTUM", d.direction,
                    getattr(d, "pa_note", "n/a")))
            ai = dict(ai_engine.last_info)
            if not agreed:
                self.last_reject[a] = "AI engine did not agree"
                await learn.rec(self.db, a, d, "ai_no" if ai else "ai_fail", self.feed.payout(a), ai)
                continue
            if time.time() - entry_ts > config.MAX_SIGNAL_DELAY_SEC:
                log.info("Dropping delayed signal %s", a)
                await learn.rec(self.db, a, d, "late", self.feed.payout(a), ai)
                continue
            await learn.rec(self.db, a, d, "sent", self.feed.payout(a), ai)
            await self.publish(a, d, price, entry_ts, rows)
            self.seen.add(key)
            self.last_sig[a] = time.time()
            sent += 1
        if len(self.seen) > 5000:
            self.seen = set(list(self.seen)[-2000:])

    async def publish(self, asset, d, price, scan_ts, rows=None):
        """Send an already confirmed signal. It is final: never cancelled afterwards."""
        entry_ts = d.entry_ts
        sid = await self.db.add_signal({
            "asset": asset, "direction": d.direction, "score": int(round(d.score)), "created_ts": int(time.time()),
            "entry_ts": entry_ts, "expiry_ts": entry_ts + config.EXPIRY_SEC, "signal_price": price,
            "payout": self.feed.payout(asset),
            "analysis": {"passed": d.passed, "adx": 0, "rsi": 0, "t5": d.trend5, "t15": d.trend15,
                         "score": d.score, "strategy": d.strategy}})
        text = formatter.format_signal(self.feed.name(asset), d.direction, d.passed, d.trend5, d.trend15, entry_ts)
        msgs = await self.send(text, asset, d.direction, rows, self.feed.name(asset), self.feed.payout(asset))
        await self.db.set_msgs(sid, msgs)
        self.sig_count += 1
        log.info("Signal #%s %s %s score %.1f engines=%s entry=%s", sid, asset, d.direction, d.score, d.passed, entry_ts)
        asyncio.create_task(self.track(sid, asset, d.direction, entry_ts, d, msgs))

    async def settle(self, asset, direction, entry_ts, count=30):
        """entry = open of the candle starting at entry_ts; expiry = close of the candle starting at entry_ts+60."""
        rows = await self.feed.fresh_history(asset, 60, count)
        by_t = {r["t"]: r for r in rows}
        a, b = by_t.get(entry_ts), by_t.get(entry_ts + 60)
        if not a or not b:
            return None
        e, x = a["o"], b["c"]
        if abs(x - e) <= 1e-9 * max(1.0, abs(e)):
            res = "DRAW"
        else:
            res = "WIN" if ((x > e) == (direction == "CALL")) else "LOSS"
        return e, x, res

    async def track(self, sid, asset, direction, entry_ts, d=None, msgs=None):
        try:
            await asyncio.sleep(max(0, entry_ts + config.EXPIRY_SEC + 4 - time.time()))
            out = None
            for _ in range(12):
                try:
                    out = await self.settle(asset, direction, entry_ts)
                except Exception as e:  # noqa
                    log.debug("settle retry: %s", e)
                if out:
                    break
                await asyncio.sleep(5)
            if not out:
                await self.db.log_error("tracker", f"no reliable data to settle signal {sid}")
                return
            e, x, res = out
            await self.db.set_result(sid, e, x, res)
            if msgs and d:
                txt = formatter.format_signal(self.feed.name(asset), direction, d.passed, d.trend5, d.trend15, entry_ts, res)
                if res == "LOSS":
                    txt += "\n\n\U0001F501 Martingale 1: checking the next 2 min..."
                for chat_id, mid in msgs:
                    await self.edit(chat_id, mid, txt)
            self.after_result(asset, res, entry_ts)
            if res == "LOSS" and msgs and d:
                asyncio.create_task(self.track_mg(sid, asset, direction, entry_ts, d, msgs))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa
            log.exception("tracker failed")
            await self.db.log_error("tracker", e)

    async def track_mg(self, sid, asset, direction, entry_ts, d, msgs):
        """Information only. After a LOSS: would the same direction, entered the moment the first trade expired, have won?"""
        try:
            mg_ts = entry_ts + config.EXPIRY_SEC
            await asyncio.sleep(max(0, mg_ts + config.EXPIRY_SEC + 4 - time.time()))
            out = None
            for _ in range(12):
                try:
                    out = await self.settle(asset, direction, mg_ts)
                except Exception as ex:  # noqa
                    log.debug("mg settle retry: %s", ex)
                if out:
                    break
                await asyncio.sleep(5)
            res = out[2] if out else "n/a"
            label = {"WIN": "\u2705 PROFIT", "LOSS": "\u274C LOSS", "DRAW": "\u2796 DRAW"}.get(res, "no data")
            log.info("MG1 #%s %s %s -> %s", sid, asset, direction, res)
            txt = formatter.format_signal(self.feed.name(asset), direction, d.passed, d.trend5, d.trend15, entry_ts, "LOSS")
            txt += "\n\n\U0001F501 Martingale 1 (next 2 min, same direction): " + label
            for chat_id, mid in msgs:
                await self.edit(chat_id, mid, txt)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa
            log.exception("mg tracker failed")

    async def resolve_pending(self):
        import json
        for s in await self.db.pending():
            try:
                out = await self.settle(s["asset"], s["direction"], s["entry_ts"], count=300)
                if not out:
                    continue
                await self.db.set_result(s["id"], *out)
                try:
                    an = json.loads(s.get("analysis") or "{}")
                    msgs = json.loads(s.get("msgs") or "[]")
                    txt = formatter.format_signal(self.feed.name(s["asset"]), s["direction"], an.get("passed", []), an.get("t5", "Neutral"), an.get("t15", "Neutral"), s["entry_ts"], out[2])
                    for chat_id, mid in msgs:
                        await self.edit(chat_id, mid, txt)
                except Exception:
                    pass
                self.after_result(s["asset"], out[2], s["entry_ts"])
            except Exception:
                pass

    def after_result(self, asset, res, entry_ts):
        """Only the asset that lost rests, for 5 minutes after expiry. Other assets keep running."""
        if res == "LOSS":
            self.loss_until[asset] = entry_ts + config.EXPIRY_SEC + config.LOSS_COOLDOWN_SEC
