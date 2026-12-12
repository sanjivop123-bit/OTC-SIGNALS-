"""Independent tests for each price-action engine plus data validation.

Fixtures are deterministic hand-built OHLC shapes. Passing them demonstrates that the
rules behave as designed; it does NOT demonstrate real-world profitability.
"""
import pathlib
import re
from datetime import datetime, timedelta, timezone

import fixtures as F
from engines import breakout_engine, reversal_engine, time_movement_engine, trend_engine
from engines.common import CALL, NO_TRADE, PUT, Candle, validate_candles

NOW = datetime(2026, 12, 1, 10, 30, 2, tzinfo=timezone.utc)


def after_close(c):
    return c[-1].ts + timedelta(seconds=62)


# ----------------------------------------------------------------------------- trend
def test_trend_continuation_call():
    c = F.mk(F.trend_up_points())
    r = trend_engine.analyze(c, now=after_close(c))
    assert r.decision == CALL
    assert r.evidence["setup"] == "pullback_resumption"
    assert r.reasons and r.strength > 50


def test_trend_continuation_put_uses_bearish_wording():
    c = F.mk(F.mirror_points(F.trend_up_points()))
    r = trend_engine.analyze(c, now=after_close(c))
    assert r.decision == PUT
    assert any("lower highs" in x or "lower lows" in x for x in r.reasons)
    assert not any("higher highs" in x for x in r.reasons)


def test_trend_sideways_rejected():
    r = trend_engine.analyze(F.mk(F.sideways_points()))
    assert r.decision == NO_TRADE and r.rejections


def test_trend_rejects_weak_signal_candle():
    pts = F.trend_up_points()
    p = pts[-2][3]
    pts[-1] = (p, p + 0.0016, p - 0.0002, p + 0.0003)  # tiny body, big upper wick
    r = trend_engine.analyze(F.mk(pts))
    assert r.decision == NO_TRADE


# --------------------------------------------------------------------------- breakout
def test_confirmed_breakout_call_and_put():
    r = breakout_engine.analyze(F.mk(F.breakout_points("confirmed")))
    assert r.decision == CALL and r.evidence["touches"] >= 2 and r.evidence["retest_held"]
    r = breakout_engine.analyze(F.mk(F.mirror_points(F.breakout_points("confirmed"))))
    assert r.decision == PUT


def test_false_breakout_rejected():
    r = breakout_engine.analyze(F.mk(F.breakout_points("false")))
    assert r.decision == NO_TRADE
    assert any("false breakout" in x for x in r.rejections)


def test_wick_through_level_is_not_a_breakout():
    r = breakout_engine.analyze(F.mk(F.breakout_points("wick")))
    assert r.decision == NO_TRADE
    assert any("never closed beyond" in x for x in r.rejections)


def test_breakout_candle_alone_waits_for_confirmation():
    pts = F.breakout_points("confirmed")[:-3]  # stop right after the breakout candle
    r = breakout_engine.analyze(F.mk(pts))
    assert r.decision == NO_TRADE
    assert any("awaiting" in x for x in r.rejections)


# ---------------------------------------------------------------------------- reversal
def test_reversal_confirmation_call_and_put():
    r = reversal_engine.analyze(F.mk(F.reversal_points("confirmed")))
    assert r.decision == CALL
    assert r.evidence["candles_after_choch"] >= 1
    r = reversal_engine.analyze(F.mk(F.mirror_points(F.reversal_points("confirmed"))))
    assert r.decision == PUT
    assert any("sweep above swing high" in x for x in r.reasons)


def test_liquidity_sweep_without_choch_is_rejected():
    r = reversal_engine.analyze(F.mk(F.reversal_points("no_confirm")))
    assert r.decision == NO_TRADE
    assert any("no CHOCH" in x for x in r.rejections)


def test_large_move_alone_does_not_trigger_reversal():
    r = reversal_engine.analyze(F.mk(F.reversal_points("big_move_only")))
    assert r.decision == NO_TRADE


def test_liquidity_sweep_evidence_recorded():
    r = reversal_engine.analyze(F.mk(F.reversal_points("confirmed")))
    assert r.evidence["sweep_low"] < r.evidence["swept_level"] < r.evidence["choch_level"]


# ------------------------------------------------------------------------------- time
def test_time_engine_compression_then_expansion():
    c = F.mk(F.time_expansion_points())
    r = time_movement_engine.analyze(c, now=after_close(c))
    assert r.decision == CALL
    assert r.evidence["compressed"] and r.evidence["expansion_breakout"]


def test_time_engine_steady_movement():
    c = F.mk(F.steady_up_points())
    assert time_movement_engine.analyze(c, now=after_close(c)).decision == CALL


def test_time_engine_sideways_rejected():
    c = F.mk(F.sideways_points())
    assert time_movement_engine.analyze(c, now=after_close(c)).decision == NO_TRADE


def test_time_engine_insufficient_movement_for_expiry():
    pts, p = F.chop(1.0, 22, 0.0006), 1.0
    for _ in range(8):  # consistent but tiny drift
        pts.append(F.bar(p, p + 0.00004, 0.00002, 0.00002))
        p += 0.00004
    c = F.mk(pts)
    r = time_movement_engine.analyze(c, now=after_close(c))
    assert r.decision == NO_TRADE
    assert any("insufficient" in x for x in r.rejections)


def test_time_alone_is_not_a_signal_when_setup_is_old():
    c = F.mk(F.steady_up_points())
    r = time_movement_engine.analyze(c, now=c[-1].ts + timedelta(seconds=60 + 300))
    assert r.decision == NO_TRADE
    assert any("too old" in x for x in r.rejections)


# ------------------------------------------------------------------------ data quality
def _clean(n=45):
    return F.align_to_now(F.pad_front(F.trend_up_points(), n), NOW)


def test_validate_accepts_clean_data():
    c, issues = validate_candles(_clean(), 60, NOW, 20, 30)
    assert issues == [] and len(c) == 45


def test_stale_candles_detected():
    _, issues = validate_candles(_clean(), 60, NOW + timedelta(minutes=5), 20, 30)
    assert any(i.startswith("STALE_DATA") for i in issues)


def test_missing_candles_detected():
    c = _clean()
    del c[-10]
    _, issues = validate_candles(c, 60, NOW, 20, 30)
    assert any(i.startswith("MISSING_CANDLES") for i in issues)


def test_duplicate_candles_detected():
    c = _clean()
    c.insert(-5, c[-6])
    _, issues = validate_candles(c, 60, NOW, 20, 30)
    assert any(i.startswith("DUPLICATE_CANDLE") for i in issues)


def test_invalid_ohlc_detected():
    c = _clean()
    b = c[-3]
    c[-3] = Candle(b.ts, b.open, b.high, b.low, b.high + 1)
    _, issues = validate_candles(c, 60, NOW, 20, 30)
    assert any(i.startswith("INVALID_OHLC") for i in issues)


def test_incomplete_candle_is_dropped_not_used():
    c = _clean()
    forming = Candle(c[-1].ts + timedelta(seconds=60), 1.0, 1.1, 0.9, 1.05)
    used, issues = validate_candles(c + [forming], 60, NOW, 20, 30)
    assert issues == [] and used[-1].ts == c[-1].ts


def test_insufficient_history_detected():
    _, issues = validate_candles(_clean()[-10:], 60, NOW, 20, 30)
    assert any(i.startswith("INSUFFICIENT_DATA") for i in issues)


# --------------------------------------------------------------------- no-indicator rule
def test_no_indicator_logic_in_source():
    """AST scan: no identifier, attribute, import or function name refers to an indicator."""
    import ast

    banned = {"rsi", "macd", "ema", "sma", "bollinger", "stochastic", "adx", "atr", "moving_average", "talib", "ta"}
    root = pathlib.Path(__file__).resolve().parent.parent
    files = list((root / "engines").glob("*.py")) + [root / "master_signal_engine.py"]
    hits = []
    for f in files:
        for node in ast.walk(ast.parse(f.read_text())):
            names = []
            if isinstance(node, ast.Name):
                names.append(node.id)
            elif isinstance(node, ast.Attribute):
                names.append(node.attr)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, ast.arg):
                names.append(node.arg)
            elif isinstance(node, ast.alias):
                names += node.name.split(".")
            for n in names:
                if any(part in banned for part in n.lower().split("_")) or n.lower() in banned:
                    hits.append(f"{f.name}: {n}")
    assert not hits, hits
