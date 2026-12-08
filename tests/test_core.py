"""Tests use SYNTHETIC candles purely to verify code logic. They say nothing about real Quotex performance."""
import asyncio, pathlib, random
import pandas as pd
from otcbot import indicators as ind, strategy, formatter, backtest, config


def make(n=400, drift=0.00004, seed=1, start=1_700_000_000):
    random.seed(seed); p = 1.1; rows = []
    for i in range(n):
        o = p; c = o + drift + random.gauss(0, 0.00012)
        rows.append({"t": start + 60 * i, "o": o, "h": max(o, c) + abs(random.gauss(0, .00005)), "l": min(o, c) - abs(random.gauss(0, .00005)), "c": c})
        p = c
    return rows


def test_indicator_ranges():
    df = pd.DataFrame(make())
    assert 0 <= ind.rsi(df.c).iloc[-1] <= 100
    assert ind.atr(df).iloc[-1] > 0
    a, p, m = ind.adx(df)
    assert 0 <= a.iloc[-1] <= 100


def test_no_lookahead_in_indicators():
    rows = make(300); df = pd.DataFrame(rows)
    full = ind.ema(df.c, 21).iloc[199]; cut = ind.ema(df.c.iloc[:200], 21).iloc[-1]
    assert abs(full - cut) < 1e-12


def test_expiry_is_fixed_two_minutes():
    assert config.EXPIRY_SEC == 120
    assert "Expiry: 2 Minutes" in formatter.format_signal("USD/EGP (OTC)", "PUT", ["EMA"], "Bearish", "Bearish", 1_700_000_000)


def test_formatter_layout():
    t = formatter.format_signal("USD/EGP (OTC)", "PUT", ["EMA", "RSI", "MACD", "MTF"], "Bearish", "Bearish", 1_700_000_000)
    assert "Asset: USD/EGP (OTC)" in t and "Signal: 🔴 PUT" in t and "Entry Time:" in t and "Result" not in t
    assert "✅ WIN" in formatter.format_signal("X", "CALL", [], "Bullish", "Bullish", 1_700_000_000, "WIN")


def test_chart_renders():
    from otcbot import chart
    assert chart.make_chart(make(80), "EUR/USD (OTC) (85%) | TF: M1", "CALL")[:4] == b"\x89PNG"


def test_wait_on_insufficient_data():
    d = strategy.analyse(make(30), make(100), make(100))
    assert d.direction == "WAIT" and d.reject


def test_low_payout_rejected():
    r = make(300); d = strategy.analyse(r, r[::5], r[::15], payout=50)
    assert d.direction == "WAIT"


def test_strategy_never_returns_invalid_direction():
    for s in range(15):
        r = make(400, seed=s, drift=random.choice([-6e-5, 0, 6e-5]))
        d = strategy.analyse(r, backtest.resample(pd.DataFrame(r), 5), backtest.resample(pd.DataFrame(r), 15))
        assert d.direction in ("CALL", "PUT", "WAIT")
        if d.direction != "WAIT":
            assert d.score >= config.MIN_SCORE


def test_resample_only_complete_buckets():
    out = backtest.resample(pd.DataFrame(make(100, start=1_700_000_000 + 60)), 5)
    assert all((o["t"] % 300) == 0 for o in out)


def test_backtest_runs_and_reports():
    rep = backtest.run(make(700, drift=5e-5, seed=3), payout=85, min_score=3)
    assert "overall" in rep and rep["overall"]["trades"] == rep["overall"]["win"] + rep["overall"]["loss"] + rep["overall"]["draw"]
    assert "error" in backtest.run(make(50))


def test_settle_logic_win_loss_draw():
    from otcbot.engine import Engine
    class F:
        def __init__(s, e, x): s.rows = [{"t": 1000, "o": e, "h": 2, "l": 0, "c": e}, {"t": 1060, "o": e, "h": 2, "l": 0, "c": x}]
        async def history(s, *a): return s.rows
    async def go(e, x, d):
        return (await Engine(F(e, x), None, None, None, None).settle("X", d, 1000))[2]
    assert asyncio.run(go(1.0, 1.1, "CALL")) == "WIN"
    assert asyncio.run(go(1.0, 1.1, "PUT")) == "LOSS"
    assert asyncio.run(go(1.0, 1.0, "CALL")) == "DRAW"


def test_settle_returns_none_when_data_missing():
    from otcbot.engine import Engine
    class F:
        async def history(s, *a): return [{"t": 1000, "o": 1, "h": 1, "l": 1, "c": 1}]
    assert asyncio.run(Engine(F(), None, None, None, None).settle("X", "CALL", 1000)) is None


def test_db_sqlite_roundtrip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path); monkeypatch.setattr(config, "DATABASE_URL", "")
    from otcbot.store import DB
    async def go():
        db = DB(); await db.init()
        await db.upsert_user(5, "u", True)
        sid = await db.add_signal({"asset": "EURUSD_otc", "direction": "CALL", "score": 5, "created_ts": 1, "entry_ts": 60, "expiry_ts": 180, "signal_price": 1.1})
        await db.set_result(sid, 1.1, 1.2, "WIN")
        return await db.recipients(), await db.stats(0), await db.last_results(3)
    r, s, l = asyncio.run(go())
    assert r == [5] and s == {"WIN": 1} and l == ["WIN"]


def test_no_order_placement_anywhere():
    for p in pathlib.Path(__file__).parent.parent.glob("otcbot/*.py"):
        assert "place_order(" not in p.read_text(), p
