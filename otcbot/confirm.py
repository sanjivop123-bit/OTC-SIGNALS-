"""Silent confirmation step: a setup is only sent after the NEXT closed 1M candle confirms it."""
from . import pa_signal  # must be first: it puts backend/signal_engine on sys.path
from engines.common import classify_structure  # noqa: E402


last_reason = ""


def confirmed(master, asset, direction, trigger_close, c1_rows, c5_rows, now, strong_solo=False):
    """True when the candle after the trigger holds the move and nothing points the other way."""
    global last_reason
    last = c1_rows[-1]
    sign = 1 if direction == "CALL" else -1
    if sign * (last["c"] - last["o"]) <= 0 or sign * (last["c"] - trigger_close) <= 0:
        last_reason = "confirm candle did not follow direction"
        return False
    c5 = pa_signal.to_candles(c5_rows)
    ev = master.evaluate(asset, pa_signal.to_candles(c1_rows), c5, now)
    checks = ev.get("checks", {})
    if checks.get("entry_data_issues") or checks.get("htf_data_issues"):
        last_reason = "data issue"
        return False
    if any(r["decision"] in ("CALL", "PUT") and r["decision"] != direction for r in ev["engines"].values()):
        last_reason = "opposing engine"
        return False
    allowed = {"up" if direction == "CALL" else "down"}
    if strong_solo:
        allowed |= {"sideways", "unclear"}
    if classify_structure(c5)["structure"] not in allowed:
        last_reason = "HTF structure not aligned"
        return False
    last_reason = "ok"
    return True
