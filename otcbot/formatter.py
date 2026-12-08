"""ONE place that builds the subscriber-facing Telegram message (layout from the user's reference screenshot)."""
import datetime as dt
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW"}


def tstr(ts: int) -> str:
    return dt.datetime.utcfromtimestamp(int(ts) + config.TZ_OFFSET_MIN * 60).strftime("%H:%M:%S")


def analysis_text(direction: str, passed, t5: str, t15: str) -> str:
    bull = direction == "CALL"
    w = "bullish" if bull else "bearish"
    parts = []
    if "EMA" in passed:
        parts.append(f"EMA 9/21/50 are stacked {w}")
    if "RSI" in passed:
        parts.append("RSI momentum is " + ("rising" if bull else "falling"))
    if "MACD" in passed:
        parts.append("MACD is " + ("above" if bull else "below") + " its signal line")
    if "ADX" in passed:
        parts.append("ADX confirms a strong trend")
    if "Candle" in passed:
        parts.append("the latest candle confirms the move")
    s = "; ".join(parts) or "Multiple indicators agree"
    if "MTF" in passed:
        s += f". 5M ({t5}) and 15M ({t15}) trends agree"
    return s[0].upper() + s[1:] + "."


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
