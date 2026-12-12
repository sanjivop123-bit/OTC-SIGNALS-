"""ONE place that builds the subscriber-facing Telegram message (layout from the user's reference screenshot)."""
import datetime as dt
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW", "CANCELLED": "🚫 CANCELLED - setup changed before entry, do not trade"}


def tstr(ts: int) -> str:
    return dt.datetime.utcfromtimestamp(int(ts) + config.TZ_OFFSET_MIN * 60).strftime("%H:%M:%S")


# Plain-English wording for the AI Analysis line (no engine names, no jargon labels).
_STRUCTURE = {
    "breakout": {
        "CALL": "Price has closed above a key resistance level with a strong candle and is holding above it.",
        "PUT": "Price has closed below a key support level with a strong candle and is holding below it.",
    },
    "reversal": {
        "CALL": "Sellers failed to push lower and buyers have taken control, signalling a bullish reversal from support.",
        "PUT": "Buyers failed to push higher and sellers have taken control, signalling a bearish reversal from resistance.",
    },
    "trend": {
        "CALL": "The price continues to exhibit strong bullish momentum with higher highs and higher lows.",
        "PUT": "The price continues to exhibit strong bearish momentum with lower highs and lower lows.",
    },
}
_MOVE = {
    "CALL": "Upward movement is steady and picking up speed, enough to carry through the 2-minute expiry.",
    "PUT": "Downward movement is steady and picking up speed, enough to carry through the 2-minute expiry.",
}


def analysis_text(direction: str, passed, t5: str, t15: str) -> str:
    """One or two plain sentences describing why the signal fired (price action only, no indicators).
    `passed` = the confirming engines."""
    side = "CALL" if direction == "CALL" else "PUT"
    passed = list(passed or [])
    sentences = []
    for key in ("breakout", "reversal", "trend"):   # most specific structure first; one is enough
        if key in passed:
            sentences.append(_STRUCTURE[key][side])
            break
    if "time" in passed:
        sentences.append(_MOVE[side])
    if not sentences:
        sentences.append("Price action confirms a %s setup." % ("bullish" if side == "CALL" else "bearish"))
    return " ".join(sentences[:2])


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
