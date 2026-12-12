"""ONE place that builds the subscriber-facing Telegram message (layout from the user's reference screenshot)."""
import datetime as dt
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW", "CANCELLED": "🚫 CANCELLED - setup changed before entry, do not trade"}


def tstr(ts: int) -> str:
    return dt.datetime.utcfromtimestamp(int(ts) + config.TZ_OFFSET_MIN * 60).strftime("%H:%M:%S")


# Plain-English wording for the AI Analysis line (no engine names, no jargon labels).
_STRUCTURE = {
    "breakout": {
        "CALL": "Price has broken above resistance with a strong bullish candle.",
        "PUT": "Price has broken below support with a strong bearish candle.",
    },
    "reversal": {
        "CALL": "Price has rejected support and is showing a bullish reversal.",
        "PUT": "Price has rejected resistance and is showing a bearish reversal.",
    },
    "trend": {
        "CALL": "The price continues to exhibit strong bullish momentum with higher highs and higher lows.",
        "PUT": "The price continues to exhibit strong bearish momentum with lower highs and lower lows.",
    },
}
def analysis_text(direction: str, passed, t5: str, t15: str) -> str:
    """One short plain sentence (price action only). `passed` = the confirming engines."""
    side = "CALL" if direction == "CALL" else "PUT"
    for key in ("trend", "breakout", "reversal"):
        if key in (passed or []):
            return _STRUCTURE[key][side]
    return "Price action confirms a %s setup." % ("bullish" if side == "CALL" else "bearish")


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
        f"💡 AI Analysis: {analysis_text(direction, passed, t5, t15)}",
        bar,
    ]
    if result in STATUS:
        lines.append(f"📌 Result: {STATUS[result]}")
    return "\n".join(lines)
