"""Basic scenario tests for otcbot.price_action (run: python -m pytest tests/test_price_action.py)."""
import random
from otcbot import price_action as pa

T0 = 1_700_000_040 // 60 * 60


def build(deltas, start=100.0, wick=0.02, seed=1):
    rnd, q, rows = random.Random(seed), start, []
    for i, d in enumerate(deltas):
        o, cl = q, q + d
        rows.append({"t": T0 + i * 60, "o": o, "h": max(o, cl) + wick * rnd.random() + 0.005,
                     "l": min(o, cl) - wick * rnd.random() - 0.005, "c": cl})
        q = cl
    return rows


def now(rows):
    return rows[-1]["t"] + 62


UP = [0.12, 0.12, 0.12, -0.06, -0.06] * 10 + [0.14, 0.2, 0.25]


def test_trend_call():
    r = build(UP)
    assert pa.master(r, now(r))["side"] == "CALL"


def test_trend_put():
    r = build([-d for d in UP])
    assert pa.master(r, now(r))["side"] == "PUT"


def test_sideways_no_trade():
    r = build([0.05, -0.05] * 30)
    assert pa.master(r, now(r))["side"] is None


def test_breakout_call():
    r = build(([0.12, 0.13, 0.12, -0.12, -0.13, -0.12] * 7)[:42] + [0.0, 0.0, 0.45])
    assert pa.master(r, now(r))["side"] == "CALL"


def test_stale_and_gap_rejected():
    r = build(UP)
    assert pa.master(r, r[-1]["t"] + 300)["reason"] == "stale data"
    g = r[:-10] + r[-9:]
    assert pa.master(g, now(g))["reason"] == "gap or duplicate candle"
