"""ONE place that builds the subscriber-facing Telegram message (layout from the user's reference screenshot)."""
import datetime as dt
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW", "CANCELLED": "🚫 CANCELLED - setup changed before entry, do not trade"}


def tstr(ts: int) -> str:
    return dt.datetime.utcfromtimestamp(int(ts) + config.TZ_OFFSET_MIN * 60).strftime("%H:%M:%S")


ENGINE_TEXT = {"trend": "Trend with momentum", "breakout": "Breakout", "reversal": "Reversal", "time": "Time with movement"}


def analysis_text(direction: str, passed, t5: str, t15: str) -> str:
    """Price-action wording only (no indicators). `passed` = the confirming engines."""
    parts = []
    names = [ENGINE_TEXT.get(p, str(p)) for p in passed]
    if names:
        parts.append("Price action - " + " + ".join(names))
    if t5 in ("Bullish", "Bearish"):
        parts.append(f"5M structure {t5.lower()}")
    return ", ".join(parts) or "Price action confirmed"


def format_signal(name: str, direction: str, passed, t5: str, t15: str, entry_ts: int, result=None) -> str:
    sig = "🟢 CALL" if direction == "CALL" else "🔴 PUT"
    bar = "━" * 22
    lines = [
        f"🔷 {config.HEADER}",
        bar,
        f"📊 Asset: {name}",
        f"🕐 Entry Time: {tstr(entry_ts)}",
        "⏳ Expiry: 2 Minutes",
        f"🎯 Signal: {sig}",
        f"🧠 AI Analysis: {analysis_text(direction, passed, t5, t15)}",
        bar,
    ]
    if result in STATUS:
        lines.append(f"📌 Result: {STATUS[result]}")
    return "\n".join(lines)
