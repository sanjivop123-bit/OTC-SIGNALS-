"""Live price-action wiring tests. Synthetic candles / fake master ONLY: they verify code logic, not market performance."""
import asyncio
import pathlib
import re
import time
from datetime import datetime, timedelta, timezone

from otcbot import config, formatter, pa_signal
from otcbot.engine import Engine


def rows(n, start=1_700_000_040, step=60, base=1.1):
    return [{"t": start + step * i, "o": base, "h": base + 0.0002, "l": base - 0.0002, "c": base} for i in range(n)]


class FakeMaster:
    """Returns a canned signal so we test the adapter/engine logic, not the strategy."""
    def __init__(self, sig=None, final=None):
        self.sig, self.final, self.decision_log = sig, final, []
        self.cfg = type("C", (), {"min_score": 60})()

    def generate_signal(self, asset, c1, c5, now):
        return self.sig

    def revalidate_at_entry(self, signal, c1, c5, now):
        return self.final


def pending_sig(decision="CALL", planned=1_700_000_400):
    return {"decision": decision, "status": "PENDING_ENTRY", "planned_entry_time": datetime.fromtimestamp(planned, tz=timezone.utc).isoformat(),
            "score": 72.5, "engine_confirmations": ["trend", "breakout"], "strategy_name": "Price Action Confluence (breakout+trend)",
            "checks": {"htf_structure": {"structure": "up"}}, "explanation": ""}


def test_to_candles_sorted_deduped_tz_aware():
    r = rows(5); r = [r[3], r[1], r[1], r[0], r[4], r[2]]
    c = pa_signal.to_candles(r)
    assert [x.ts for x in c] == sorted({x.ts for x in c}) and len(c) == 5
    assert all(x.ts.tzinfo is not None for x in c)


def test_analyse_maps_pending_signal():
    d = pa_signal.analyse(FakeMaster(pending_sig("PUT")), "EURUSD_otc", rows(60), rows(30, step=300), 85.0)
    assert d.direction == "PUT" and d.entry_ts == 1_700_000_400 and d.passed == ["trend", "breakout"]
    assert d.trend5 == "Bullish" and d.score == 72.5 and d.adx == 0.0


def test_analyse_no_trade_gives_wait_with_reason():
    sig = {"decision": "NO TRADE", "status": "REJECTED", "planned_entry_time": None, "explanation": "HTF structure is sideways - rejected", "checks": {}}
    d = pa_signal.analyse(FakeMaster(sig), "X", rows(60), rows(30, step=300), 85.0)
    assert d.direction == "WAIT" and "sideways" in d.reject


def test_low_payout_rejected_before_engines_run():
    class Boom(FakeMaster):
        def generate_signal(self, *a):
            raise AssertionError("must not be called")
    d = pa_signal.analyse(Boom(), "X", rows(60), rows(30, step=300), config.MIN_PAYOUT - 1)
    assert d.direction == "WAIT" and "payout" in d.reject


def test_decision_log_is_bounded():
    m = FakeMaster(pending_sig()); m.decision_log = [{}] * 500
    pa_signal.analyse(m, "X", rows(60), rows(30, step=300), 90.0)
    assert len(m.decision_log) <= 200


def test_real_master_rejects_flat_market_and_stale_data():
    m = pa_signal.new_master()
    c1 = rows(80)
    now = datetime.fromtimestamp(c1[-1]["t"] + 62, tz=timezone.utc)
    d = pa_signal.analyse(m, "X", c1, rows(40, step=300, start=c1[-1]["t"] - 40 * 300 + 60), 90.0, now=now)
    assert d.direction == "WAIT"                              # flat synthetic market -> no trade
    stale_now = datetime.fromtimestamp(c1[-1]["t"] + 3600, tz=timezone.utc)
    d2 = pa_signal.analyse(m, "X", c1, rows(40, step=300), 90.0, now=stale_now)
    assert d2.direction == "WAIT" and "DATA_QUALITY" in d2.reject


def test_expiry_is_two_minutes_from_planned_entry():
    seen = {}

    class DB:
        async def add_signal(self, s): seen.update(s); return 1
        async def set_msgs(self, *a): pass

    class Feed:
        def name(self, a): return a
        def payout(self, a): return 85.0

    async def send(*a): return []

    async def go():
        e = Engine(Feed(), DB(), send, None, None)
        e.master = FakeMaster(pending_sig(planned=int(time.time()) + 3600))
        d = pa_signal.analyse(e.master, "X", rows(60), rows(30, step=300), 85.0)
        task_holder = []
        orig = asyncio.create_task
        asyncio.create_task = lambda c: (task_holder.append(c), c.close())[0]   # do not actually run the tracker here
        try:
            await e.publish("X", d, 1.1, 0, None)
        finally:
            asyncio.create_task = orig
    asyncio.run(go())
    assert seen["expiry_ts"] - seen["entry_ts"] == 120 == config.EXPIRY_SEC


def test_formatter_price_action_text_has_no_indicator_names():
    t = formatter.format_signal("EUR/USD (OTC)", "CALL", ["trend", "reversal"], "Bullish", "n/a", 1_700_000_000)
    assert "strong bullish momentum" in t and "2-minute" not in t
    assert not re.search(r"\b(EMA|RSI|MACD|ADX|ATR)\b", t)
    assert "CANCELLED" in formatter.format_signal("X", "CALL", [], "Neutral", "n/a", 1_700_000_000, "CANCELLED")


def test_no_indicator_code_left_in_live_path():
    root = pathlib.Path(__file__).parent.parent / "otcbot"
    for name in ("strategy.py", "indicators.py", "analysis.py", "lab.py"):
        assert not (root / name).exists(), name
    for name in ("engine.py", "pa_signal.py", "formatter.py", "telegram_app.py"):
        txt = (root / name).read_text()
        assert not re.search(r"import indicators|\bind\.(ema|rsi|macd|adx|atr)\b|strategy\.analyse", txt), name
