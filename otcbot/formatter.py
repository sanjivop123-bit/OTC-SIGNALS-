"""ONE place that builds the subscriber-facing Telegram message.
Layout follows the reference text from the project brief. If a screenshot spec differs, edit ONLY this file."""
from . import config

STATUS = {"WIN": "✅ WIN", "LOSS": "❌ LOSS", "DRAW": "➖ DRAW", None: "Awaiting validation"}


def display_asset(sym: str) -> str:
    base = sym.replace("_otc", "").replace("_OTC", "")
    if len(base) == 6 and base.isalpha():
        base = f"{base[:3]}/{base[3:]}"
    return f"{base.upper()} OTC" if "_otc" in sym.lower() else base.upper()


def format_signal(asset: str, direction: str, passed, trend5: str, score: int, result=None) -> str:
    head = "🟢 CALL ↑" if direction == "CALL" else "🔴 PUT ↓"
    analysis = " + ".join(p for p in passed if p != "MTF") or "Multi-indicator"
    return "\n".join([
        config.HEADER,
        "",
        head,
        "",
        f"Asset: {display_asset(asset)}",
        "Timeframe: 1 Minute",
        "Expiry: 2 Minutes",
        f"Analysis: {analysis}",
        f"5M Trend: {trend5}",
        f"Signal Strength: {score}/6",
        f"Status: {STATUS.get(result, 'Awaiting validation')}",
    ])
