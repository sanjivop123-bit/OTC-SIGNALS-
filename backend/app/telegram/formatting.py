from __future__ import annotations


def format_analysis_summary(asset: str, result: dict) -> str:
    """Plain-text structure summary (observation only - this is NOT a trade signal)."""
    cls = result.get("classification", {})
    lines = [f"{asset} - structure: {cls.get('state', 'n/a')} (trend {cls.get('trend', 'n/a')})"]
    ev = cls.get("last_event")
    if ev:
        lines.append(f"last event: {ev['kind']} {ev['direction']} @ {ev['level']}")
    lines.append(f"candles analysed: {result.get('candles_analysed', 0)}")
    return "\n".join(lines)
