"""Scanner + publisher + 2-minute result tracker. Prediction and broker settlement are separate concepts:
RESULT here = price comparison on candle data (entry open vs expiry close), not a broker statement."""
import asyncio
import datetime as dt
import logging
import time
import json
import os
from . import config, strategy, formatter, analysis, lab, pa_engine

LAB_ON = os.getenv("INDICATOR_LAB", "off").strip().lower() == "on"
V2_MODE = os.getenv("ENGINE_V2", "off").strip().lower()   # off | shadow | live

log = logging.getLogger("engine")


class Engine:
    def __init__(self, feed, db, send, edit, notify_admin):
        self.feed, self.db = feed, db
        self.send, self.edit, self.notify_admin = send, edit, notify_admin
        self.on = True
        self.enabled = set()          # admin-enabled assets (empty = all tradable)
        self.seen = set()
        self.last_sig = {}
        self.boost_until = 0.0
        self.paused_day = None
        self.last_scan = 0.0
        self.last_reject = {}
        self.bad_scans = 0            # consecutive scans where (almost) no asset delivered data
        self.scan_count = 0
        self.sig_count = 0
        self.bad_until = {}           # assets that timed out -> skipped briefly so healthy assets get scanned
        self.good_seen = False        # at least one healthy scan since the last (re)connect
        self.lab_pend, self.lab_stats, self.lab_n, self.lab_loaded = {}, {}, 0, False

    async def load(self):
        v = await self.db.get_setting("enabled_assets", "")
        self.enabled = {x for x in v.split(",") if x}
        self.on = (await self.db.get_setting("engine_on", "1")) == "1"
        # restore the daily-loss pause after a restart/deploy (it used to live only in memory and reset on every deploy)
        try:
            day = int(dt.datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=dt.timezone.utc).timestamp())
            if (await self.db.stats(day)).get("LOSS", 0) >= config.MAX_DAILY_LOSSES:
                self.paused_day = dt.datetime.utcnow().date()
        except Exception:  # noqa
            pass

    async def save(self):
        await self.db.set_setting("enabled_assets", ",".join(sorted(self.enabled)))
        await self.db.set_setting("engine_on", "1" if self.on else "0")

    def min_score(self):
        return min(6, config.MIN_SCORE + (1 if time.time() < self.boost_until else 0))

    def cooldown(self):
        return config.COOLDOWN_SEC * (2 if time.time() < self.boost_until else 1)

    async def run(self):
        while True:
            nxt = (int(time.time() // 60) + 1) * 60
            await asyncio.sleep(max(0, nxt + 2 - time.time()))   # 2s after the 1M candle closed
            try:
                if self.on and self.feed.connected:
                    await self.scan(nxt)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa
                log.exception("scan failed")
                await self.notify_admin("scan", f"{type(e).__name__}: {e}")

    async def scan(self, entry_ts: int):
        today = dt.datetime.utcnow().date()
        if self.paused_day == today and not LAB_ON:
            return          # with the lab on we keep scanning (measuring) but never publish while paused
        self.last_scan = time.time()
        self.scan_count += 1
        assets = [a for a in self.feed.tradable() if not self.enabled or a in self.enabled]
        # Payout is rejected anyway, so do not download candles for assets below MIN_PAYOUT.
        # Fetching all ~40 assets every minute overloads the small Render instance (timeouts / stale data).
        pay = lambda a: self.feed.payout(a) or 0
        eligible = [a for a in assets if pay(a) >= config.MIN_PAYOUT and self.bad_until.get(a, 0) < time.time()]
        for a in assets:
            if a not in eligible and pay(a) < config.MIN_PAYOUT:
                self.last_reject[a] = f"payout {pay(a):.0f}% below minimum {config.MIN_PAYOUT}"
        assets = sorted(eligible, key=pay, reverse=True)[:int(__import__("os").environ.get("MAX_SCAN_ASSETS", "12"))]
        sem = asyncio.Semaphore(config.CONCURRENCY)
        cands = []

        async def one(a):
            async with sem:
                try:
                    res = await asyncio.gather(self.feed.candles(a, 60, 200), self.feed.candles(a, 300, 120, max_age_candles=2),
                                               self.feed.candles(a, 900, 120, max_age_candles=2), return_exceptions=True)
                    for x in res:
                        if isinstance(x, BaseException):
                            raise x
                    c1, c5, c15 = res
                    if not c1 or c1[-1]["t"] != entry_ts - 60:
                        self.last_reject[a] = "stale/missing 1M data"
                        return
                    if not c5 or not c15:
                        self.last_reject[a] = "stale/missing HTF data"
                        return
                    if LAB_ON:
                        await self.lab_step(a, c1, c5)
                    d = strategy.analyse(c1, c5, c15, self.feed.payout(a), self.min_score())
                    if V2_MODE in ("shadow", "live"):
                        try:
                            v2 = analysis.analyse_v2(c1, c5, c15)
                            vk = ("v2", a, int(c1[-1]["t"]))
                            if v2.direction != "WAIT" and vk not in self.seen:
                                self.seen.add(vk)
                                asyncio.create_task(self.v2_track(a, v2, entry_ts))
                            if V2_MODE == "live" and d.direction != "WAIT" and v2.direction != d.direction:
                                d.direction, d.reject = "WAIT", "v2: " + (v2.reject or "direction mismatch")
                        except Exception as ex:  # noqa
                            log.warning("v2 analysis failed: %s", ex)
                    self.last_reject[a] = d.reject or "signal"
                    if d.direction != "WAIT":
                        cands.append((a, d, c1[-1]["c"], c1[-70:]))
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa
                    self.last_reject[a] = f"error {type(e).__name__}"
                    if isinstance(e, asyncio.TimeoutError):
                        self.bad_until[a] = time.time() + 180
        await asyncio.gather(*(one(a) for a in assets))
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
        cands.sort(key=lambda x: (x[1].score, x[1].adx), reverse=True)
        sent = 0
        for a, d, price, rows in cands:
            if sent >= config.MAX_SIGNALS_PER_SCAN or self.paused_day == today:
                break
            key = (a, d.candle_t)
            if key in self.seen or time.time() - self.last_sig.get(a, 0) < self.cooldown():
                continue
            if time.time() - entry_ts > config.MAX_SIGNAL_DELAY_SEC:
                log.info("Dropping delayed signal %s", a)
                continue
            await self.publish(a, d, price, entry_ts, rows)
            self.seen.add(key)
            self.last_sig[a] = time.time()
            sent += 1
        if len(self.seen) > 5000:
            self.seen = set(list(self.seen)[-2000:])

    async def publish(self, asset, d, price, entry_ts, rows=None):
        sid = await self.db.add_signal({
            "asset": asset, "direction": d.direction, "score": d.score, "created_ts": int(time.time()),
            "entry_ts": entry_ts, "expiry_ts": entry_ts + config.EXPIRY_SEC, "signal_price": price,
            "payout": self.feed.payout(asset),
            "analysis": {"passed": d.passed, "adx": round(d.adx, 1), "rsi": round(d.rsi, 1), "t5": d.trend5, "t15": d.trend15}})
        text = formatter.format_signal(self.feed.name(asset), d.direction, d.passed, d.trend5, d.trend15, entry_ts)
        msgs = await self.send(text, asset, d.direction, rows, self.feed.name(asset), self.feed.payout(asset))
        await self.db.set_msgs(sid, msgs)
        self.sig_count += 1
        log.info("Signal #%s %s %s %s/6", sid, asset, d.direction, d.score)
        asyncio.create_task(self.track(sid, asset, d.direction, entry_ts, d, msgs))

    async def lab_step(self, a, c1, c5=None):
        """Measure each indicator's real 2-min accuracy. Uses candles already fetched by the scan (no extra API calls)."""
        try:
            if not self.lab_loaded:
                self.lab_loaded = True
                try:
                    old = json.loads(await self.db.get_setting("lab_stats", "{}") or "{}")
                    for nm, bk in old.items():
                        for b, wl in bk.items():
                            s = self.lab_stats.setdefault(nm, {}).setdefault(b, [0, 0])
                            s[0] += wl[0]; s[1] += wl[1]
                except Exception:  # noqa
                    pass
            by_t = {r["t"]: r for r in c1}
            keep = []
            for t_sig, vt, adx_ok in self.lab_pend.get(a, []):
                o, x = by_t.get(t_sig + 60), by_t.get(t_sig + 120)
                if o and x:
                    up, dn = x["c"] > o["o"], x["c"] < o["o"]
                    if up or dn:
                        for nm, vv in vt.items():
                            if vv == 0:
                                continue
                            win = (vv == 1) == up
                            for b in (("all", "adx25") if adx_ok else ("all",)):
                                s = self.lab_stats.setdefault(nm, {}).setdefault(b, [0, 0])
                                s[0 if win else 1] += 1
                elif c1[-1]["t"] < t_sig + 240:
                    keep.append((t_sig, vt, adx_ok))
            df = strategy.to_df(c1[-150:])
            vt = lab.votes(df)
            try:
                if c5:
                    d5 = strategy.to_df(c5[-120:])
                    vt.update(lab.setup_votes(df, d5))
                    vt.update(pa_engine.lab_votes(df, d5))
            except Exception as ex:  # noqa
                log.debug("setup_votes: %s", ex)
            ax = float(lab.ind.adx(df)[0].iloc[-1])
            keep.append((int(c1[-1]["t"]), vt, ax >= 25))
            self.lab_pend[a] = keep
            self.lab_n += 1
            if self.lab_n % 30 == 0:
                await self.db.set_setting("lab_stats", json.dumps(self.lab_stats))
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa
            log.warning("lab_step failed: %s", ex)

    async def v2_track(self, asset, v2, entry_ts):
        """Shadow tracking: settle a V2 signal like a real one and keep win/loss tallies in settings (nothing is sent to users)."""
        try:
            await asyncio.sleep(max(0, entry_ts + config.EXPIRY_SEC + 4 - time.time()))
            out = None
            for _ in range(8):
                try:
                    out = await self.settle(asset, v2.direction, entry_ts)
                except Exception:  # noqa
                    out = None
                if out:
                    break
                await asyncio.sleep(5)
            if not out:
                return
            res = out[2]
            st = json.loads(await self.db.get_setting("v2_stats", "{}") or "{}")
            for k in ("all", asset):
                s = st.setdefault(k, {"WIN": 0, "LOSS": 0, "DRAW": 0})
                s[res] = s.get(res, 0) + 1
            await self.db.set_setting("v2_stats", json.dumps(st))
            log.info("V2 %s %s %s %s (all=%s)", V2_MODE, asset, v2.direction, res, st["all"])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa
            log.exception("v2_track failed")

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
                for chat_id, mid in msgs:
                    await self.edit(chat_id, mid, txt)
            await self.after_result()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa
            log.exception("tracker failed")
            await self.db.log_error("tracker", e)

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
                await self.after_result()
            except Exception:
                pass

    async def after_result(self):
        last = await self.db.last_results(3)
        if len(last) == 3 and all(r == "LOSS" for r in last) and time.time() >= self.boost_until:
            self.boost_until = time.time() + 3600
            await self.notify_admin("risk", "3 consecutive losses: min score +1 and cooldown x2 for 60 minutes")
        day = int(dt.datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=dt.timezone.utc).timestamp())
        st = await self.db.stats(day)
        if st.get("LOSS", 0) >= config.MAX_DAILY_LOSSES and self.paused_day != dt.datetime.utcnow().date():
            self.paused_day = dt.datetime.utcnow().date()
            await self.notify_admin("risk", f"Daily loss limit {config.MAX_DAILY_LOSSES} reached: scanning paused until 00:00 UTC")
