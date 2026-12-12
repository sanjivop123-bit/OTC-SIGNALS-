"""Tests use SYNTHETIC candles purely to verify code logic. They say nothing about real Quotex performance."""
import asyncio, pathlib, random
from otcbot import formatter, config


def make(n=400, drift=0.00004, seed=1, start=1_700_000_000):
    random.seed(seed); p = 1.1; rows = []
    for i in range(n):
        o = p; c = o + drift + random.gauss(0, 0.00012)
        rows.append({"t": start + 60 * i, "o": o, "h": max(o, c) + abs(random.gauss(0, .00005)), "l": min(o, c) - abs(random.gauss(0, .00005)), "c": c})
        p = c
    return rows


def test_expiry_is_fixed_two_minutes():
    assert config.EXPIRY_SEC == 120
    assert "Expiry: 2 Minutes" in formatter.format_signal("USD/EGP (OTC)", "PUT", ["trend"], "Bearish", "Bearish", 1_700_000_000)


def test_formatter_layout():
    t = formatter.format_signal("USD/EGP (OTC)", "PUT", ["trend", "breakout"], "Bearish", "Bearish", 1_700_000_000)
    assert "Asset: USD/EGP (OTC)" in t and "Signal: 🔴 PUT" in t and "Entry Time:" in t and "Result" not in t
    assert "✅ WIN" in formatter.format_signal("X", "CALL", [], "Bullish", "Bullish", 1_700_000_000, "WIN")


def test_chart_renders():
    from otcbot import chart
    assert chart.make_chart(make(80), "EUR/USD (OTC) (85%) | TF: M1", "CALL")[:4] == b"\x89PNG"


def test_settle_logic_win_loss_draw():
    from otcbot.engine import Engine
    class F:
        def __init__(s, e, x): s.rows = [{"t": 1000, "o": e, "h": 2, "l": 0, "c": e}, {"t": 1060, "o": e, "h": 2, "l": 0, "c": x}]
        async def history(s, *a): return s.rows
        async def fresh_history(s, *a): return s.rows
    async def go(e, x, d):
        return (await Engine(F(e, x), None, None, None, None).settle("X", d, 1000))[2]
    assert asyncio.run(go(1.0, 1.1, "CALL")) == "WIN"
    assert asyncio.run(go(1.0, 1.1, "PUT")) == "LOSS"
    assert asyncio.run(go(1.0, 1.0, "CALL")) == "DRAW"


def test_settle_returns_none_when_data_missing():
    from otcbot.engine import Engine
    class F:
        async def history(s, *a): return [{"t": 1000, "o": 1, "h": 1, "l": 1, "c": 1}]
        async def fresh_history(s, *a): return await s.history()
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
