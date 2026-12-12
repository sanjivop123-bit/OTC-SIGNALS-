"""Guards the two things that silently stop all signals."""
import os

from otcbot import pa_signal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_run_installs_tickfeed_after_trend_tuning():
    src = open(os.path.join(ROOT, "run.py")).read()
    assert src.index("trend_tuning.apply()") < src.index("tickfeed.apply()")


def _m1(n, start=0, skip=()):
    return [{"t": start + i * 60, "o": i, "h": i + 2, "l": i - 1, "c": i + 1} for i in range(n) if i not in skip]


def test_5m_built_from_1m_when_broker_5m_is_missing():
    rows = pa_signal.best_htf(_m1(203), [])
    assert len(rows) == 40 and rows[-1]["t"] == 39 * 300
    assert rows[0] == {"t": 0, "o": 0, "h": 6, "l": -1, "c": 5}


def test_broker_5m_kept_when_healthy():
    broker = [{"t": i * 300, "o": 1, "h": 2, "l": 0, "c": 1} for i in range(40)]
    assert pa_signal.best_htf(_m1(200), broker) is broker


def test_no_candles_are_invented_across_a_hole():
    assert pa_signal.best_htf(_m1(200, skip={150}), []) == []
