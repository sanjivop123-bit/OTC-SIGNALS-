"""Master signal engine tests (deterministic fixtures; not evidence of profitability)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import fixtures as F
from engines.common import CALL, NO_TRADE, PUT, Candle, EngineResult
from master_signal_engine import (STATUS_CANCELLED, STATUS_CONFIRMED, STATUS_PENDING, STATUS_REJECTED,
                                  MasterConfig, MasterSignalEngine)

NOW = datetime(2026, 12, 1, 10, 30, 2, tzinfo=timezone.utc)
ASSET = "EURUSD-OTC"


def confluence_1m(now=NOW, extra=()):
    return F.align_to_now(F.pad_front(F.breakout_points("confluence") + list(extra)), now)


@pytest.fixture
def m():
    return MasterSignalEngine()


def stub_engines(m, **results):
    base = {k: EngineResult(k) for k in ("trend", "breakout", "reversal", "time")}
    base.update(results)
    m._run_engines = lambda c1, now: base


def res(name, decision, strength):
    return EngineResult(name, decision, strength, reasons=[f"{name} stub"])


# ------------------------------------------------------------------------ happy path
def test_confluence_produces_call_with_full_structure(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == CALL and s["status"] == STATUS_PENDING
    for k in ("signal_id", "asset", "planned_entry_time", "expiry", "strategy_name", "engine_confirmations",
              "score", "explanation", "data_timestamp", "status"):
        assert s[k] not in (None, "")
    assert s["asset"] == ASSET and s["expiry"] == "2 minutes" and s["expiry_seconds"] == 120
    assert set(s["engine_confirmations"]) == {"breakout", "time"}
    assert set(s["engine_decisions"]) == {"trend", "breakout", "reversal", "time"}


def test_advance_notice_is_not_entry_time(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    planned = datetime.fromisoformat(s["planned_entry_time"])
    assert (planned - NOW).total_seconds() >= m.cfg.advance_notice_seconds
    assert planned.second == 0  # aligned to a 1-minute candle boundary
    assert s["status"] == STATUS_PENDING  # not "entered" at notification time


def test_score_is_not_described_as_probability(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert "not a probability" in s["score_note"].lower()
    assert "%" not in s["explanation"] and "probab" not in s["explanation"].lower()


def test_put_signal_on_mirrored_data(m):
    pts = F.mirror_points(F.pad_front(F.breakout_points("confluence")))
    s = m.generate_signal(ASSET, F.align_to_now(pts, NOW), F.aligned_5m_down(NOW), NOW)
    assert s["decision"] == PUT


# ---------------------------------------------------------------------- rejections
def test_single_engine_is_not_enough(m):
    c1 = F.align_to_now(F.pad_front(F.trend_up_points()), NOW)
    s = m.generate_signal(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and s["status"] == STATUS_REJECTED
    assert "need 2" in s["explanation"]


def test_conflicting_engine_outputs(m):
    stub_engines(m, trend=res("trend", CALL, 85), reversal=res("reversal", PUT, 80))
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "CONFLICT" in s["explanation"]


def test_weak_opposing_engine_still_blocks(m):
    stub_engines(m, trend=res("trend", CALL, 85), breakout=res("breakout", CALL, 80),
                 time=res("time", PUT, 30))
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "CONFLICT" in s["explanation"]


def test_sideways_higher_timeframe_rejected(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_flat(NOW), NOW)
    assert s["decision"] == NO_TRADE and "HTF" in s["explanation"]


def test_opposing_higher_timeframe_rejected(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_down(NOW), NOW)
    assert s["decision"] == NO_TRADE and "opposes" in s["explanation"]


def test_sideways_entry_market_rejected_without_structural_break(m):
    stub_engines(m, trend=res("trend", CALL, 80), time=res("time", CALL, 80))
    c1 = F.align_to_now(F.sideways_points(45), NOW)
    s = m.generate_signal(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "sideways" in s["explanation"]


def test_low_score_rejected():
    mm = MasterSignalEngine(MasterConfig(min_score=95))
    s = mm.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "below minimum" in s["explanation"]


def test_time_engine_alone_cannot_create_signal(m):
    stub_engines(m, time=res("time", CALL, 99))
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE


# ------------------------------------------------------------------------ data quality
def test_stale_candles_rejected(m):
    later = NOW + timedelta(minutes=10)
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), later)
    assert s["decision"] == NO_TRADE and "STALE_DATA" in s["explanation"]


def test_missing_candles_rejected(m):
    c1 = confluence_1m()
    del c1[-8]
    s = m.generate_signal(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "MISSING_CANDLES" in s["explanation"]


def test_duplicate_candles_rejected(m):
    c1 = confluence_1m()
    c1.insert(-4, c1[-5])
    s = m.generate_signal(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    assert s["decision"] == NO_TRADE and "DUPLICATE_CANDLE" in s["explanation"]


def test_incomplete_last_candle_never_used_as_confirmation(m):
    c1 = confluence_1m()
    ref = m.evaluate(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    forming = Candle(c1[-1].ts + timedelta(seconds=60), c1[-1].close, 1.2, 1.0, 1.15)  # wild, still forming
    got = m.evaluate(ASSET, c1 + [forming], F.aligned_5m_up(NOW), NOW)
    assert got["decision"] == ref["decision"] == CALL
    assert got["data_timestamp"] == ref["data_timestamp"] and got["score"] == ref["score"]


def test_htf_data_problems_rejected(m):
    c5 = F.aligned_5m_up(NOW)[:-3]  # HTF feed lagging / missing recent candles
    s = m.generate_signal(ASSET, confluence_1m(), c5, NOW)
    assert s["decision"] == NO_TRADE and "DATA_QUALITY(5m)" in s["explanation"]


# ------------------------------------------------------------------------- duplicates
def test_duplicate_signal_prevented(m):
    a = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    b = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert a["status"] == STATUS_PENDING
    assert b["decision"] == NO_TRADE and "DUPLICATE" in b["explanation"]


def test_same_direction_within_window_is_duplicate_other_asset_is_not(m):
    m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    other = m.generate_signal("GBPUSD-OTC", confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert other["decision"] == CALL


def test_signal_allowed_again_after_dedupe_window(m):
    m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    later = NOW + timedelta(seconds=m.cfg.dedupe_window_seconds + 60)
    s = m.generate_signal(ASSET, confluence_1m(later), F.aligned_5m_up(later), later)
    assert s["decision"] == CALL


# ------------------------------------------------------------------ entry revalidation
def _entry_now(sig):
    return datetime.fromisoformat(sig["planned_entry_time"]) + timedelta(seconds=2)


def test_revalidation_confirms_when_setup_still_valid():
    # Wider extension tolerances so one more steady candle keeps the setup valid.
    from engines.breakout_engine import BreakoutConfig
    from engines.time_movement_engine import TimeMovementConfig
    mm = MasterSignalEngine(MasterConfig(engine_configs={
        "breakout": BreakoutConfig(max_extension_span_mult=8.0),
        "time": TimeMovementConfig(exhaustion_span_mult=9.0)}))
    sig = mm.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert sig["status"] == STATUS_PENDING
    t = _entry_now(sig)
    nxt = F.bar(1.0122, 1.0127, 0.00005, 0.00005)  # one more steady bullish candle
    out = mm.revalidate_at_entry(sig, confluence_1m(t, [nxt]), F.aligned_5m_up(t), t)
    assert out["status"] == STATUS_CONFIRMED and out["decision"] == CALL
    assert out["entry_revalidation"]["decision"] == CALL


def test_default_config_cancels_when_setup_becomes_overextended_by_entry(m):
    sig = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    t = _entry_now(sig)
    nxt = F.bar(1.0122, 1.0127, 0.00005, 0.00005)
    out = m.revalidate_at_entry(sig, confluence_1m(t, [nxt]), F.aligned_5m_up(t), t)
    assert out["status"] == STATUS_CANCELLED and "setup changed" in out["cancel_reasons"][0]


def test_revalidation_cancels_when_conditions_changed(m):
    sig = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    t = _entry_now(sig)
    crash = F.bar(1.0122, 1.0090, 0.00005, 0.00005)  # closes back inside the broken zone
    out = m.revalidate_at_entry(sig, confluence_1m(t, [crash]), F.aligned_5m_up(t), t)
    assert out["status"] == STATUS_CANCELLED and out["cancel_reasons"]


def test_revalidation_cancels_on_stale_data_at_entry(m):
    sig = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    t = _entry_now(sig)
    out = m.revalidate_at_entry(sig, confluence_1m(NOW), F.aligned_5m_up(t), t)  # no new candle arrived
    assert out["status"] == STATUS_CANCELLED


def test_revalidation_too_early_and_too_late(m):
    sig = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    planned = datetime.fromisoformat(sig["planned_entry_time"])
    early = m.revalidate_at_entry(sig, confluence_1m(), F.aligned_5m_up(NOW), planned - timedelta(seconds=30))
    late = m.revalidate_at_entry(sig, confluence_1m(), F.aligned_5m_up(NOW), planned + timedelta(seconds=60))
    assert early["status"] == STATUS_CANCELLED and "before planned entry" in early["cancel_reasons"][0]
    assert late["status"] == STATUS_CANCELLED and "expired" in late["cancel_reasons"][0]


def test_revalidation_of_rejected_signal_is_invalid(m):
    c1 = F.align_to_now(F.pad_front(F.trend_up_points()), NOW)
    rej = m.generate_signal(ASSET, c1, F.aligned_5m_up(NOW), NOW)
    out = m.revalidate_at_entry(rej, c1, F.aligned_5m_up(NOW), NOW)
    assert out["status"] == STATUS_CANCELLED and "not pending" in out["cancel_reasons"][0]


# ----------------------------------------------------------------------------- logging
def test_all_engine_decisions_and_reasons_are_stored(tmp_path):
    log = tmp_path / "decisions.jsonl"
    mm = MasterSignalEngine(MasterConfig(log_path=str(log)))
    mm.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    rec = mm.decision_log[0]
    assert set(rec["engine_decisions"]) == {"trend", "breakout", "reversal", "time"}
    for e in rec["engine_decisions"].values():
        assert {"decision", "strength", "reasons", "rejections", "evidence"} <= set(e)
    line = json.loads(log.read_text().splitlines()[0])
    assert line["signal_id"] == rec["signal_id"]


def test_rejected_decisions_are_logged_too(m):
    m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_flat(NOW), NOW)
    assert m.decision_log and m.decision_log[0]["decision"] == NO_TRADE and m.decision_log[0]["all_reasons"]


def test_signal_has_no_execution_or_stake_fields(m):
    s = m.generate_signal(ASSET, confluence_1m(), F.aligned_5m_up(NOW), NOW)
    assert not any(k in s for k in ("stake", "amount", "martingale", "multiplier", "order"))
