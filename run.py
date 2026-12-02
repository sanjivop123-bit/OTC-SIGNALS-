"""
OTC BOT — standalone Quotex OTC signal bot.
Keeps the legacy HONESTY signal caption layout while using OTCharts Quotex data.
Start: python run.py
"""
from __future__ import annotations
import os, asyncio, logging, time, io, threading, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.constants import ParseMode
from otc_engine import OTCSignalEngine, DEFAULT_PAIRS

logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log=logging.getLogger("otc-bot")
TOKEN=os.getenv("TELEGRAM_BOT_TOKEN","").strip()
ADMINS={int(x.strip()) for x in os.getenv("ADMIN_CHAT_IDS","").replace(";",",").split(",") if x.strip().isdigit()}
HEADER=os.getenv("SIGNAL_HEADER","🔷 HONESTY AI VIP BOT")
TZ_OFFSET=int(os.getenv("UTC_OFFSET_MIN","330"))
TZ_LABEL=os.getenv("TZ_LABEL","IST")
SCAN_SECONDS=max(20,int(os.getenv("SCAN_SECONDS","60")))
MIN_SCORE=max(3,min(5,int(os.getenv("MIN_SCORE","4"))))
PAIRS=[x.strip() for x in os.getenv("OTC_PAIRS","").split(",") if x.strip()]
EXPIRY=2
LINE="━━━━━━━━━━━━━━━━━━"
USERS=set()
ENGINE_ON=True
engine=None
last_signal={}

def local_time(ts):
    return datetime.fromtimestamp(ts,timezone.utc).astimezone(timezone(timedelta(minutes=TZ_OFFSET))).strftime("%H:%M:%S")

def signal_caption(pair, result, entry_ts):
    side="🟢 CALL" if result["direction"]=="CALL" else "🔴 PUT"
    return "\n".join([
        HEADER, LINE, f"📊 Asset: {pair}", "⏱ Timeframe: 1 Minute",
        f"🕐 Entry Time: {local_time(entry_ts)} {TZ_LABEL}",
        "⏳ Expiry: 2 Minutes", f"🎯 Signal: {side}",
        f"💪 Strength: {abs(result['score'])}/5",
        f"🧠 AI Analysis: {result['analysis']}", LINE,
        "⚠️ Trade responsibly. No signal is guaranteed. OTC prices can change quickly."
    ])

def is_admin(uid): return uid in ADMINS

async def start(update:Update, context:ContextTypes.DEFAULT_TYPE):
    uid=update.effective_user.id
    USERS.add(uid)
    kb=InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 START OTC SIGNALS",callback_data="start")],
        [InlineKeyboardButton("⏹ STOP SIGNALS",callback_data="stop")],
        [InlineKeyboardButton("📡 OTC ASSETS",callback_data="assets")],
        [InlineKeyboardButton("❓ HELP",callback_data="help")]
    ])
    await update.message.reply_text("❤️‍🔥 WELCOME TO OTC BOT\n\nQuotex OTC market analysis and 2-minute signals.\nUse the buttons below to manage signals.",reply_markup=kb)

async def help_cmd(update,context):
    await update.message.reply_text("Commands:\n/start — Menu\n/assets — Available OTC assets\n/engine — Engine status\n/startengine — Admin: enable scanning\n/stopengine — Admin: disable scanning\n/scan — Admin: scan now\n/status — API and bot status")

async def assets(update,context):
    try:
        syms=await asyncio.to_thread(engine.symbols)
        names=[s.symbol for s in syms]
        await update.message.reply_text("📡 QUOTEX OTC ASSETS\n\n"+", ".join(names[:150]))
    except Exception as e:
        await update.message.reply_text(f"Could not load OTC assets: {type(e).__name__}: {e}")

async def status(update,context):
    await update.message.reply_text(f"OTC Engine: {'ON' if ENGINE_ON else 'OFF'}\nProvider: OTCharts / Quotex\nSignal expiry: 2 minutes\nPairs configured: {len(PAIRS) if PAIRS else 'auto (all returned)'}")

async def engine_status(update,context):
    await status(update,context)

async def startengine(update,context):
    global ENGINE_ON
    if not is_admin(update.effective_user.id): return
    ENGINE_ON=True
    await update.message.reply_text("✅ OTC signal engine enabled.")

async def stopengine(update,context):
    global ENGINE_ON
    if not is_admin(update.effective_user.id): return
    ENGINE_ON=False
    await update.message.reply_text("⏸ OTC signal engine paused.")

async def scan(update,context):
    if not is_admin(update.effective_user.id): return
    await update.message.reply_text("🔎 Starting OTC scan...")
    await scan_once(context.application, manual=True)

async def buttons(update,context):
    q=update.callback_query
    await q.answer()
    if q.data=="start":
        USERS.add(q.from_user.id)
        await q.message.reply_text("🔔 Signal delivery enabled. Use /stop to pause.")
    elif q.data=="stop":
        USERS.discard(q.from_user.id)
        await q.message.reply_text("🔕 Signal delivery paused.")
    elif q.data=="assets":
        await assets_from_callback(q,context)
    elif q.data=="help":
        await q.message.reply_text("Use /start to open the menu. Signals have a 2-minute expiry.")
async def assets_from_callback(q,context):
    try:
        syms=await asyncio.to_thread(engine.symbols)
        await q.message.reply_text("📡 OTC ASSETS\n"+", ".join(s.symbol for s in syms[:100]))
    except Exception as e: await q.message.reply_text(f"Assets unavailable: {type(e).__name__}")

async def stop_user(update,context):
    USERS.discard(update.effective_user.id)
    await update.message.reply_text("🔕 You will no longer receive automatic signals. /start to resume.")

async def scan_once(app,manual=False):
    global last_signal
    try:
        symbols=await asyncio.to_thread(engine.symbols)
    except Exception as e:
        log.warning("OTCharts symbols failed: %s",e); return
    allow=set(PAIRS) if PAIRS else None
    for item in symbols:
        pair=item.symbol
        if allow and pair not in allow: continue
        try:
            result=await asyncio.to_thread(engine.analyse,pair)
            if not result or result["score_abs"]<MIN_SCORE: continue
            candle_key=(pair,result["candle_time"])
            if candle_key in last_signal: continue
            # Entry at next whole minute; 2-minute expiry is printed unchanged.
            now=time.time()
            entry_ts=(int(now//60)+1)*60
            last_signal[candle_key]=now
            if len(last_signal)>4000:
                last_signal=dict(list(last_signal.items())[-2000:])
            caption=signal_caption(pair,result,entry_ts)
            for uid in list(USERS):
                try:
                    await app.bot.send_message(uid,caption)
                except Exception as e: log.info("send to %s failed: %s",uid,type(e).__name__)
            log.info("Signal %s %s score=%s",pair,result["direction"],result["score_abs"])
        except Exception as e:
            log.debug("pair %s skipped: %s",pair,e)
        await asyncio.sleep(0.15)

async def scan_loop(app):
    while True:
        if ENGINE_ON: await scan_once(app)
        await asyncio.sleep(SCAN_SECONDS)

async def post_init(app):
    global engine
    engine=OTCSignalEngine()
    if not os.getenv("OTCHARTS_API_KEY"):
        log.error("OTCHARTS_API_KEY missing; engine will not fetch data.")
    app.create_task(scan_loop(app))

class _Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type","text/plain"); self.end_headers()
        self.wfile.write(b"OTC BOT running")
    def do_HEAD(self):
        self.send_response(200); self.end_headers()
    def log_message(self,*a): pass

def _keepalive(url):
    # Render free web services sleep after ~15 min without traffic; ping ourselves.
    while True:
        time.sleep(600)
        try: urllib.request.urlopen(url,timeout=15).read()
        except Exception as e: log.debug("keepalive failed: %s",e)

def start_health():
    port=int(os.getenv("PORT","10000"))
    srv=HTTPServer(("0.0.0.0",port),_Health)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    log.info("Health server listening on port %s",port)
    url=os.getenv("RENDER_EXTERNAL_URL")
    if url: threading.Thread(target=_keepalive,args=(url,),daemon=True).start()

def main():
    start_health()
    if not TOKEN: raise SystemExit("Set TELEGRAM_BOT_TOKEN in environment.")
    if not ADMINS: log.warning("ADMIN_CHAT_IDS is empty; admin commands disabled.")
    app=Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start",start))
    app.add_handler(CommandHandler("help",help_cmd))
    app.add_handler(CommandHandler("assets",assets))
    app.add_handler(CommandHandler("status",status))
    app.add_handler(CommandHandler("engine",engine_status))
    app.add_handler(CommandHandler("startengine",startengine))
    app.add_handler(CommandHandler("stopengine",stopengine))
    app.add_handler(CommandHandler("scan",scan))
    app.add_handler(CommandHandler("stop",stop_user))
    from telegram.ext import CallbackQueryHandler
    app.add_handler(CallbackQueryHandler(buttons))
    app.run_polling(drop_pending_updates=True)

if __name__=="__main__": main()
