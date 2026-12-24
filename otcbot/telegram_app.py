import asyncio
import datetime as dt
import json
import os
import logging
import time
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes, ExtBot
from . import config, learn
from .engine import Engine
from .market import QuotexFeed
from .store import DB

log = logging.getLogger("bot")


class App:
    def __init__(self):
        self.db = DB()
        self.feed = QuotexFeed(on_error=self.notify_admin)
        self.feed.on_new_ssid = self._auto_ssid
        self.engine = None
        self.tg = None
        self._err_ts = {}

    # ---------- plumbing ----------
    def is_admin(self, uid):
        return uid in config.ADMINS

    async def notify_admin(self, source, message):
        await self.db.log_error(source, message)
        key = (source, str(message)[:80])
        if time.time() - self._err_ts.get(key, 0) < 7200:   # same alert at most once per 2 hours
            return
        self._err_ts[key] = time.time()
        for a in config.ADMINS:
            try:
                await self.tg.bot.send_message(a, f"⚠️ [{source}] {str(message)[:300]}")
            except Exception:
                pass

    async def broadcast(self, text, asset=None, direction=None, rows=None, name=None, payout=None):
        msgs = []
        png = None
        if rows and direction:
            try:
                from . import chart
                pct = f" ({payout:.0f}%)" if payout else ""
                title = f"{name or asset}{pct} | TF: M2"
                png = chart.make_chart(rows, title, direction)
            except Exception as ex:  # noqa
                log.warning("chart failed: %s", ex)
        if png is None and asset and direction:
            try:
                from . import card
                png = card.make(asset, direction)
            except Exception as ex:  # noqa
                log.warning("card failed: %s", ex)
        audience = (await self.db.get_setting("audience")) or "admin"   # admin = only the admins get signals until /audience all
        ids = list(config.ADMINS) if audience != "all" else await self.db.recipients()
        for uid in ids:
            try:
                if png:
                    m = await self.tg.bot.send_photo(uid, png, caption=_bold(text), reply_markup=self.stop_kb())
                else:
                    m = await self.tg.bot.send_message(uid, _bold(text), reply_markup=self.stop_kb())
                msgs.append([uid, m.message_id])
            except Exception as e:  # noqa
                log.info("send to %s failed: %s", uid, type(e).__name__)
            await asyncio.sleep(0.04)
        return msgs

    async def edit(self, chat_id, mid, text):
        cap = _bold(text)
        if len(cap.encode('utf-16-le')) // 2 > 1000:   # bold letters count double; keep under Telegram's 1024 caption limit
            cap = text
        try:
            await self.tg.bot.edit_message_caption(chat_id=chat_id, message_id=mid, caption=cap, reply_markup=self.stop_kb())
            return True
        except Exception as e1:
            try:
                await self.tg.bot.edit_message_text(text, chat_id=chat_id, message_id=mid, reply_markup=self.stop_kb())
                return True
            except Exception as e2:
                if 'not modified' in str(e1).lower() or 'not modified' in str(e2).lower():
                    return True
                log.warning('result edit failed chat %s msg %s: %s | %s', chat_id, mid, e1, e2)
                return False

    async def post_init(self, application):
        self.tg = application
        await self.db.init()
        self.engine = Engine(self.feed, self.db, self.broadcast, self.edit, self.notify_admin)
        await self.engine.load()
        saved, saved_env = await self.db.get_setting("qx_ssid"), await self.db.get_setting("qx_env")
        if saved and saved_env == config.QX_SSID:   # use a /token set at runtime unless the Render env value changed since
            self.feed.ssid = saved
        application.create_task(self.feed.supervise())
        application.create_task(self.engine.run())
        application.create_task(learn.loop(self.engine))
        application.create_task(self._pending_loop())
        if not config.QX_SSID:
            await self.notify_admin("config", "QX_SSID is not set - no market data, no signals.")
        log.info("Started. DB=%s admins=%d", "postgres" if self.db.pg else "sqlite", len(config.ADMINS))

    async def _startup_resolve(self):
        await asyncio.sleep(30)
        if self.feed.connected:
            await self.engine.resolve_pending()

    async def _pending_loop(self):
        await asyncio.sleep(30)
        while True:
            try:
                if self.feed.connected:
                    await self.engine.resolve_pending()
            except Exception as ex:  # noqa
                log.debug("pending loop: %s", ex)
            await asyncio.sleep(180)

    async def post_shutdown(self, application):
        await self.feed.close()

    # ---------- user commands ----------
    async def start(self, u: Update, c: ContextTypes.DEFAULT_TYPE):
        await self.db.upsert_user(u.effective_user.id, u.effective_user.username, True)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📊 Stats", callback_data="stats")]])
        await u.message.reply_text("Welcome. You are subscribed to OTC signals (2-minute expiry).\n"
                                   "No signal is guaranteed. /stop to unsubscribe, /stats for results, /history for recent signals.", reply_markup=kb)

    @staticmethod
    def stop_kb():
        return InlineKeyboardMarkup([[InlineKeyboardButton("🔕 Stop signals", callback_data="stopsig")]])

    async def stop_cb(self, u, c):
        q = u.callback_query
        await self.db.upsert_user(q.from_user.id, q.from_user.username, False)
        await q.answer("Signals stopped. Send /start to resume.", show_alert=True)

    async def stop(self, u, c):
        await self.db.upsert_user(u.effective_user.id, u.effective_user.username, False)
        await u.message.reply_text("Unsubscribed. /start to resume.")

    async def _stats_text(self):
        day = int(dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        def fmt(s):
            w, l, d = s.get("WIN", 0), s.get("LOSS", 0), s.get("DRAW", 0)
            return f"{w}W/{l}L/{d}D" + (f" ({100 * w / (w + l):.0f}% of decided)" if w + l else "")
        return f"Today (UTC): {fmt(await self.db.stats(day))}\nAll time: {fmt(await self.db.stats(0))}\nResults are price-based, not broker settlements."

    async def stats(self, u, c):
        await u.message.reply_text(await self._stats_text())

    async def stats_cb(self, u, c):
        q = u.callback_query
        await q.answer()
        await q.message.reply_text(await self._stats_text())

    async def history(self, u, c):
        import time as _t
        rows = await self.db.fetch("SELECT * FROM signals WHERE created_ts>=? ORDER BY id DESC LIMIT 60", int(_t.time()) - 86400)
        if not rows:
            return await u.message.reply_text("📜 Last 24 hours: no signals yet.")
        ico = {"WIN": "✅", "LOSS": "❌", "DRAW": "➖"}
        w = sum(r["result"] == "WIN" for r in rows)
        l = sum(r["result"] == "LOSS" for r in rows)
        head = f"📜 Last 24 hours\n✅ Win: {w}   ❌ Loss: {l}   📊 Total: {len(rows)}" + (f"   🎯 {100 * w / (w + l):.0f}%" if w + l else "")
        await u.message.reply_text(head + "\n\n" + "\n".join(
            f"{ico.get(r['result'], '⏳')} #{r['id']} {r['asset']} {r['direction']} {r['score']}/6" for r in rows))

    async def scans_cmd(self, u, c):
        e = self.engine
        await u.message.reply_text(f"🔎 Scans: {e.scan_count}\n📡 Signals sent: {e.sig_count}\n" + await self._stats_text())

    async def help(self, u, c):
        t = "/start /stop /stats /history /status /scans"
        if self.is_admin(u.effective_user.id):
            t += ("\nAdmin: /startengine, /stopengine, /engine (panel), /engine on|off, /assets, /enable SYMBOL, /disable SYMBOL, "
                  "/users, /ban ID, /unban ID, /errors, /why, /token NEW")
        await u.message.reply_text(t)

    async def status(self, u, c):
        e = self.engine
        txt = (f"Engine: {'ON' if e.on else 'OFF'} | Quotex: {'connected' if self.feed.connected else 'DISCONNECTED'}\n"
               f"OTC assets open: {len(self.feed.tradable())} | Min score: {e.min_score():.0f}/100 | Expiry: 2 min")
        if self.is_admin(u.effective_user.id) and self.feed.last_error:
            txt += f"\nLast feed error: {self.feed.last_error[:200]}"
        await u.message.reply_text(txt)

    # ---------- admin ----------
    def _adm(f):
        async def w(self, u, c):
            if not self.is_admin(u.effective_user.id):
                return
            return await f(self, u, c)
        return w

    @_adm
    async def token(self, u, c):
        raw = "".join(c.args).strip()
        try:
            await u.message.delete()      # keep the secret out of the chat
        except Exception:
            pass
        chat = u.effective_chat.id
        if len(raw) < 20:
            return await self.tg.bot.send_message(chat, "Usage: /token YOUR_QUOTEX_TOKEN (the token value from the Quotex page).")
        ssid = config._norm_ssid(raw)
        self.feed.set_ssid(ssid)
        await self.db.set_setting("qx_ssid", ssid)
        await self.db.set_setting("qx_env", config.QX_SSID)
        self._err_ts.clear()
        key, sid = os.getenv("RENDER_API_KEY"), os.getenv("RENDER_SERVICE_ID")
        if key and sid:   # persist on Render so redeploys never ask for a new SSID (no redeploy is triggered by this)
            def _put():
                import urllib.request
                rq = urllib.request.Request(f"https://api.render.com/v1/services/{sid}/env-vars/QX_SSID", data=json.dumps({"value": ssid}).encode(),
                                            method="PUT", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"})
                urllib.request.urlopen(rq, timeout=20).read()
            try:
                await asyncio.to_thread(_put)
            except Exception as ex:  # noqa
                log.warning("Render env persist failed: %s", type(ex).__name__)
        await self.tg.bot.send_message(chat, "Token saved. Reconnecting... send /status in 30 seconds.")

    async def _auto_ssid(self, ssid):
        """Feed renewed the session via auto-login: persist it exactly like /token does."""
        await self.db.set_setting("qx_ssid", ssid)
        await self.db.set_setting("qx_env", config.QX_SSID)
        self._err_ts.clear()
        key, sid = os.getenv("RENDER_API_KEY"), os.getenv("RENDER_SERVICE_ID")
        if key and sid:
            def _put():
                import urllib.request
                rq = urllib.request.Request(f"https://api.render.com/v1/services/{sid}/env-vars/QX_SSID", data=json.dumps({"value": ssid}).encode(),
                                            method="PUT", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"})
                urllib.request.urlopen(rq, timeout=20).read()
            try:
                await asyncio.to_thread(_put)
            except Exception as ex:  # noqa
                log.warning("Render env persist failed: %s", type(ex).__name__)
        await self.notify_admin("quotex", "Auto-login OK: new Quotex session saved, reconnecting.")

    @_adm
    async def startengine(self, u, c):
        self.engine.on = True
        self.engine.paused_day = None
        await self.engine.save()
        await u.message.reply_text("▶️ Engine STARTED - scanning every minute.")

    @_adm
    async def stopengine(self, u, c):
        self.engine.on = False
        await self.engine.save()
        await u.message.reply_text("⏹ Engine STOPPED.")

    async def _engine_panel(self):
        e = self.engine
        names = [self.feed.name(x) for x in self.feed.tradable() if not e.enabled or x in e.enabled]
        ago = f"{int(time.time() - e.last_scan)}s ago" if e.last_scan else "no scan yet"
        txt = (f"⚙️ SIGNAL ENGINE: {'RUNNING 🟢' if e.on else 'STOPPED 🔴'}\n"
               f"Pairs ({len(names)}): {', '.join(names) or 'none open'}\n"
               f"Timeframe: M2 (expiry 2 min, min score {config.PA_MIN_SCORE:.0f}, cooldown {config.COOLDOWN_SEC // 60} min)\n"
               f"Feed: {'connected' if self.feed.connected else 'DISCONNECTED'} | last scan: {ago}\n"
               f"Scans: {e.scan_count} | signals sent: {e.sig_count}\n"
               f"Approved users: {await self.db.user_count()}")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("▶️ START ENGINE", callback_data="eng_start"),
             InlineKeyboardButton("⏹ STOP ENGINE", callback_data="eng_stop")],
            [InlineKeyboardButton("🔄 Refresh status", callback_data="eng_refresh")]])
        return txt[:4000], kb

    @_adm
    async def learn_cmd(self, u, c):
        hrs = int(c.args[0]) if c.args and c.args[0].isdigit() else 48
        await u.message.reply_text(await learn.summary(self.db, hrs))

    @_adm
    async def engine_cmd(self, u, c):
        a = (c.args[0].lower() if c.args else "")
        if a in ("on", "off"):
            self.engine.on = a == "on"
            self.engine.paused_day = None
            await self.engine.save()
        txt, kb = await self._engine_panel()
        await u.message.reply_text(txt, reply_markup=kb)

    async def engine_cb(self, u, c):
        q = u.callback_query
        if not self.is_admin(q.from_user.id):
            return await q.answer("Admin only", show_alert=True)
        act = q.data
        if act in ("eng_start", "eng_stop"):
            self.engine.on = act == "eng_start"
            self.engine.paused_day = None
            await self.engine.save()
        await q.answer("Engine " + ("STARTED" if self.engine.on else "STOPPED") if act != "eng_refresh" else "Refreshed")
        txt, kb = await self._engine_panel()
        try:
            await q.edit_message_text(txt, reply_markup=kb)
        except Exception:   # message not modified
            pass

    @_adm
    async def assets(self, u, c):
        t = self.feed.tradable()
        en = self.engine.enabled
        await u.message.reply_text(f"Tradable OTC ({len(t)}): " + ", ".join(t) + f"\nEnabled filter: {', '.join(sorted(en)) or 'ALL tradable'}")

    @_adm
    async def enable(self, u, c):
        if not c.args:
            return await u.message.reply_text("/enable EURUSD_otc")
        s = c.args[0]
        if s not in self.feed.assets:
            return await u.message.reply_text("Unknown OTC symbol. See /assets.")
        self.engine.enabled.add(s)
        await self.engine.save()
        await u.message.reply_text(f"Enabled {s}")

    @_adm
    async def disable(self, u, c):
        if c.args:
            self.engine.enabled.discard(c.args[0])
            await self.engine.save()
        await u.message.reply_text(f"Enabled filter: {', '.join(sorted(self.engine.enabled)) or 'ALL tradable'}")

    @_adm
    async def users(self, u, c):
        await u.message.reply_text(f"Registered users: {await self.db.user_count()} | Admins: {len(config.ADMINS)}")

    @_adm
    async def ban(self, u, c):
        if c.args and c.args[0].isdigit():
            await self.db.set_ban(int(c.args[0]), True)
            await u.message.reply_text("Banned.")

    @_adm
    async def unban(self, u, c):
        if c.args and c.args[0].isdigit():
            await self.db.set_ban(int(c.args[0]), False)
            await u.message.reply_text("Unbanned.")

    @_adm
    async def errors(self, u, c):
        rows = await self.db.fetch("SELECT ts,source,message FROM errors ORDER BY id DESC LIMIT 8")
        await u.message.reply_text("\n".join(f"{time.strftime('%H:%M:%S', time.gmtime(r['ts']))} {r['source']}: {r['message'][:120]}" for r in rows) or "No errors.")

    @_adm
    async def why(self, u, c):
        r = self.engine.last_reject
        txt = ("Last scan decisions:\n" + "\n".join(f"{k}: {str(v)[:120]}" for k, v in list(r.items())[:25])) if r else "No scan yet."
        await u.message.reply_text(txt[:4000])

    @_adm
    async def audience(self, u, c):
        if c.args and c.args[0].lower() in ("admin", "all"):
            await self.db.set_setting("audience", c.args[0].lower())
        cur = (await self.db.get_setting("audience")) or "admin"
        await u.message.reply_text("Signals go to: %s\nUse /audience admin or /audience all" % ("ALL users" if cur == "all" else "admins only"))

    def build(self):
        app = Application.builder().bot(BoldBot(config.TOKEN)).post_init(self.post_init).post_shutdown(self.post_shutdown).build()
        from telegram.ext import CallbackQueryHandler
        for name, fn in [("start", self.start), ("stop", self.stop), ("stats", self.stats), ("history", self.history),
                         ("help", self.help), ("status", self.status), ("engine", self.engine_cmd), ("learn", self.learn_cmd), ("token", self.token), ("assets", self.assets),
                         ("enable", self.enable), ("disable", self.disable), ("users", self.users), ("ban", self.ban),
                         ("unban", self.unban), ("errors", self.errors), ("why", self.why), ("audience", self.audience),
                         ("scans", self.scans_cmd), ("startengine", self.startengine), ("stopengine", self.stopengine),
                         ("start_engine", self.startengine), ("stop_engine", self.stopengine)]:
            app.add_handler(CommandHandler(name, fn))
        app.add_handler(CallbackQueryHandler(self.engine_cb, pattern="^eng_(start|stop|refresh)$"))
        app.add_handler(CallbackQueryHandler(self.stats_cb, pattern="^stats$"))
        app.add_handler(CallbackQueryHandler(self.stop_cb, pattern="^stopsig$"))
        return app


class BoldBot(ExtBot):
    """Every plain-text message/caption the bot sends is shown in bold letters."""
    async def send_message(self, chat_id, text, *a, **k):
        if not k.get("parse_mode"):
            text = _bold(text)
        return await super().send_message(chat_id, text, *a, **k)

    async def edit_message_text(self, text, *a, **k):
        if not k.get("parse_mode"):
            text = _bold(text)
        return await super().edit_message_text(text, *a, **k)

    async def send_photo(self, chat_id, photo, caption=None, *a, **k):
        if caption and not k.get("parse_mode"):
            caption = _bold(caption)
        return await super().send_photo(chat_id, photo, caption, *a, **k)


def _bold(text: str) -> str:
    """Bold look for plain-text Telegram messages (Unicode sans-serif bold); emojis/punctuation unchanged."""
    out = []
    for ch in str(text):
        o = ord(ch)
        if 65 <= o <= 90:
            out.append(chr(0x1D5D4 + o - 65))
        elif 97 <= o <= 122:
            out.append(chr(0x1D5EE + o - 97))
        elif 48 <= o <= 57:
            out.append(chr(0x1D7EC + o - 48))
        else:
            out.append(ch)
    return "".join(out)
