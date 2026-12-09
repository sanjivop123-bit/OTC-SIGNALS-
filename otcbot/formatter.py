"""ONE place that builds the subscriber-facing Telegram message (layout from the user's reference screenshot)."""
import datetime as dt
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW"}


def tstr(ts: int) -> str:
    return dt.datetime.utcfromtimestamp(int(ts) + config.TZ_OFFSET_MIN * 60).strftime("%H:%M:%S")


def analysis_text(direction: str, passed, t5: str, t15: str) -> str:
    bull = direction == "CALL"
    parts = []
    if "EMA" in passed:
        parts.append("EMA 9/21/50 stacked " + ("bullish" if bull else "bearish"))
    if "MACD" in passed:
        parts.append("MACD " + ("rising" if bull else "falling"))
    if "RSI" in passed:
        parts.append("RSI " + ("rising" if bull else "falling"))
    if "ADX" in passed:
        parts.append("ADX strong")
    if "Candle" in passed:
        parts.append("candle confirms")
    if "MTF" in passed:
        parts.append(f"5M trend {t5}, 15M trend {t15}")
    return ", ".join(parts) or "Multiple indicators agree"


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
