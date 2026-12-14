"""Strong breakout / reversal may signal alone, but never against the 5m structure."""
from datetime import datetime, timezone

import master_signal_engine as ms
from engines.common import CALL, NO_TRADE, PUT, EngineResult


def _run(monkeypatch, strength, htf, engine="reversal", threshold=80.0, trend=None):
    res = {k: EngineResult(k) for k in ("trend", "breakout", "reversal", "time")}
    res[engine] = EngineResult(engine, CALL, strength)
    if trend:
        res["trend"] = EngineResult("trend", trend, 90.0)
    eng = ms.MasterSignalEngine(ms.MasterConfig(strong_solo_strength=threshold))
    monkeypatch.setattr(ms, "validate_candles", lambda c, *a, **k: ([], []))
    monkeypatch.setattr(ms, "classify_structure", lambda c: {"structure": htf})
    monkeypatch.setattr(eng, "_run_engines", lambda c, now: res)
    monkeypatch.setattr(eng, "_sideways", lambda c: None)
    return eng.evaluate("X", [], [], datetime.now(timezone.utc))["decision"]


def test_strong_reversal_or_breakout_alone_signals(monkeypatch):
    for engine in ("reversal", "breakout"):
        for htf in ("up", "sideways", "unclear"):
            assert _run(monkeypatch, 85, htf, engine) == CALL


def test_never_against_higher_timeframe_or_other_engine(monkeypatch):
    assert _run(monkeypatch, 95, "down") == NO_TRADE
    assert _run(monkeypatch, 95, "up", trend=PUT) == NO_TRADE


def test_weak_or_disabled_keeps_old_rules(monkeypatch):
    assert _run(monkeypatch, 70, "up") == NO_TRADE
    assert _run(monkeypatch, 95, "up", threshold=0) == NO_TRADE
