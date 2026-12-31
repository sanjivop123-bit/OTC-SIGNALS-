"""Central configuration. Values come from environment variables only."""
import os
import re


def _int(name, default, lo=None, hi=None):
    try:
        v = int(os.getenv(name, str(default)))
    except ValueError:
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMINS = {int(x) for x in re.split(r"[,;\s]+", os.getenv("ADMIN_CHAT_IDS", "")) if x.lstrip("-").isdigit()}
def _norm_ssid(v: str) -> str:
    """Accept a bare session token, a quoted value, or the full 42["authorization",...] frame."""
    v = v.strip().strip('"').strip("'").strip()
    if v and not v.startswith("42["):
        demo = os.getenv("QX_DEMO", "1") != "0"
        v = '42["authorization",{"session":"%s","isDemo":%d,"tournamentId":0}]' % (v, 1 if demo else 0)
    return v


QX_SSID = _norm_ssid(os.getenv("QX_SSID", ""))
QX_DEMO = os.getenv("QX_DEMO", "1") != "0"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

EXPIRY_SEC = 120  # FIXED: every signal expires in exactly 2 minutes. Never configurable.
MIN_SCORE = _int("MIN_SCORE", 5, 3, 6)   # legacy (indicator engine); unused by the price-action engine
try:
    PA_MIN_SCORE = max(40.0, min(95.0, float(os.getenv("PA_MIN_SCORE", "60"))))   # internal setup-quality threshold (0-100)
except ValueError:
    PA_MIN_SCORE = 60.0
MIN_PAYOUT = _int("MIN_PAYOUT", 70, 0, 100)
ADVANCE_NOTICE_SEC = _int("ADVANCE_NOTICE_SEC", 30, 5, 120)   # signal lead time; entry = next 1M boundary after this (was 60 -> entry came one extra minute later)
ADX_MIN = _int("ADX_MIN", 20, 10, 40)
COOLDOWN_SEC = _int("COOLDOWN_SEC", 0, 0, 7200)   # per-asset cooldown after a signal: OFF by default (0)
LOSS_COOLDOWN_SEC = _int("LOSS_COOLDOWN_SEC", 0, 0, 7200)   # extra block after an asset's own loss: OFF by default (0)
MAX_SIGNALS_PER_SCAN = _int("MAX_SIGNALS_PER_SCAN", 2, 1, 10)
MAX_SIGNAL_DELAY_SEC = _int("MAX_SIGNAL_DELAY_SEC", 20, 5, 40)
MAX_DAILY_LOSSES = _int("MAX_DAILY_LOSSES", 6, 1, 50)
CONCURRENCY = _int("SCAN_CONCURRENCY", 6, 1, 8)
HEADER = os.getenv("SIGNAL_HEADER", "HONESTY QUOTEX BOT")
TZ_OFFSET_MIN = _int("TZ_OFFSET_MIN", 330, -720, 840)   # entry-time display, default IST (UTC+5:30)
