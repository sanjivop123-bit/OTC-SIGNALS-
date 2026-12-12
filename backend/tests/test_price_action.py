import re
from pathlib import Path

import pytest

from app.price_action import analyze, parse_candles
from app.price_action.candle import candle_metrics, candle_structure, check_series, completed_only
from app.price_action.classify import detect_sideways
from app.price_action.displacement import detect_displacement
from app.price_action.liquidity import detect_liquidity_sweeps
from app.price_action.retest import detect_retests
from app.price_action.strength import candle_strength, movement_speed
from app.price_action.structure import detect_structure_breaks, label_swings, trend_from_labels
from app.price_action.swings import Swing, find_swings
from app.price_action.zones import find_zones
from tests.helpers import DOWN, UP, build, c


def test_validation_and_series():
    for bad in ({"t": 0, "o": 2, "h": 1, "l": 1, "c": 2}, {"t": 0, "o": 1, "h": 2, "l": 0, "c": 1},
                {"t": 0, "o": float("nan"), "h": 2, "l": 1, "c": 1}):
        with pytest.raises(ValueError):
            parse_candles([bad])
    cs = [c(0, 1, 2, 1, 2), c(2, 1, 2, 1, 2), c(2, 1, 2, 1, 2)]
    text = " ".join(check_series(cs))
    assert "gap" in text and "duplicate" in text


def test_completed_metrics_structure():
    cs = build([10, 11, 12])
    assert len(completed_only(cs, now=150)) == 2
    m = candle_metrics(c(0, 10, 14, 9, 12))
    assert (m.body, m.upper_wick, m.lower_wick, m.direction) == (2, 2, 1, "bullish")
    assert candle_structure(c(0, 12, 12, 10, 10)).shape == "marubozu"
    assert candle_structure(c(0, 12, 12.1, 10, 12)).direction == "doji"


@pytest.mark.parametrize("closes,trend,highs,lows,way,against,opp", [
    (UP, "uptrend", "HH", "HL", "bullish", 10.0, "bearish"),
    (DOWN, "downtrend", "LH", "LL", "bearish", 30.0, "bullish")])
def test_swings_labels_bos_choch(closes, trend, highs, lows, way, against, opp):
    cs = build(closes + [against])
    sw = find_swings(cs)
    assert {s.kind for s in sw} == {"high", "low"}
    lab = label_swings(sw)
    assert {highs, lows} <= {x.label for x in lab}
    assert trend_from_labels(lab) == trend
    br = detect_structure_breaks(cs, sw)
    assert ("BOS", way) in {(b.kind, b.direction) for b in br}
    assert (br[-1].kind, br[-1].direction) == ("CHOCH", opp)


def test_zones():
    sw = [Swing(1, 60, "high", 10.0, 3), Swing(5, 300, "high", 10.05, 7), Swing(8, 480, "low", 8, 10)]
    zones = find_zones(sw, tol=0.1)
    assert [(z.kind, z.touches) for z in zones] == [("resistance", 2)]


def test_liquidity_sweep_vs_break():
    base = [c(0, 9, 10, 8.5, 9.5), c(1, 9.5, 9.8, 9, 9.2)]
    sw = [Swing(0, 0, "high", 10, 0)]
    swept = detect_liquidity_sweeps(base + [c(2, 9.2, 10.5, 9.1, 9.7)], sw)
    assert [(s.side, s.implied) for s in swept] == [("buy_side", "bearish")]
    assert detect_liquidity_sweeps(base + [c(2, 9.2, 10.5, 9.1, 10.4)], sw) == []


def test_displacement():
    cs = build([10, 10.1, 10, 10.1, 10, 10.1], wick=0.02)
    assert detect_displacement(cs + [c(6, 10.1, 11.12, 10.08, 11.1)])[-1].direction == "bullish"
    assert not [d for d in detect_displacement(cs + [c(6, 10.1, 12.5, 10, 10.9)]) if d.index == 6]


def test_retest_held_and_failed():
    cs = build(UP)
    br = detect_structure_breaks(cs, find_swings(cs))
    b = br[0]
    n = b.index + 1
    held = cs[:n] + [c(n, b.close, b.close, b.level - 0.01, b.level + 0.3)]
    failed = cs[:n] + [c(n, b.close, b.close, b.level - 1, b.level - 0.8)]
    assert detect_retests(held, [b], tol=0.05)[0].status == "held"
    assert detect_retests(failed, [b], tol=0.05)[0].status == "failed"


def test_strength_and_speed():
    assert candle_strength(c(0, 10, 12, 10, 12), 0.5).label == "strong"
    mv = movement_speed(build([10, 10.1, 10.2, 10.4, 10.8, 11.6, 13]))
    assert (mv.direction, mv.pace) == ("up", "accelerating")


def test_sideways_and_classification():
    cs = build([10, 10.5, 11, 10.5] * 12 + [10])
    res = analyze(cs)
    assert res.sideways.is_sideways and res.classification.state == "sideways"
    trending = build([10 + i * 0.5 for i in range(40)])
    assert not detect_sideways(trending, [], []).is_sideways
    assert analyze(build(UP)).classification.state == "insufficient_data"
    assert analyze([]).candles_analysed == 0


def test_no_indicators_in_code():
    banned = re.compile(r"\b(rsi|macd|ema|sma|bollinger|stochastic|adx|atr)\b|moving[_ ]average", re.I)
    for f in (Path(__file__).parents[1] / "app").rglob("*.py"):
        assert not banned.search(f.read_text()), f
