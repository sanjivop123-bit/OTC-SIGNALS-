"""Logic tests for the backtester. Candles here are SYNTHETIC and used only to verify logic; they are never reported as results."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from backtest import metrics as M
from backtest.adapters import SingleEngineAdapter, planned_entry
from backtest.data import DataError, build_dataset, load_csv_dataset
from backtest.run_backtest import main as cli_main
from backtest.simulator import SimConfig, Simulator
from backtest.validation import split_times, tune_on_train
from engines.common import Candle

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


def walk(n, seed=7, start=T0, base=1.1000):
    rnd, px, out = random.Random(seed), base, []
    for i in range(n):
        o = px
        c = o + rnd.gauss(0, 0.0004)
        out.append(Candle(start + i * MIN, o, max(o, c) + abs(rnd.gauss(0, 0.0002)),
                          min(o, c) - abs(rnd.gauss(0, 0.0002)), c))
        px = c
    return out


def flat(n, px=1.1):
    return [Candle(T0 + i * MIN, px, px + 0.0001, px - 0.0001, px) for i in range(n)]


def ds_of(candles, **kw):
    kw.setdefault("provider", "synthetic-test-only")
    kw.setdefault("data_kind", "other")
    return build_dataset(candles, asset="TEST", **kw)


class Scripted:
    name = "scripted"

    def __init__(self, fire_at, decision="CALL", reason=None):
        self.fire_at, self.decision, self.reason, self.calls = fire_at, decision, reason, []

    def generate(self, asset, c1, c5, now):
        self.calls.append(("gen", now, c1[-1].ts, c5[-1].ts if c5 else None))
        if c1[-1].ts == self.fire_at:
            return {"decision": self.decision, "planned_entry": planned_entry(now), "score": 70.0,
                    "engines": [self.name], "raw": None}

    def revalidate(self, sig, c1, c5, now):
        self.calls.append(("rev", now, c1[-1].ts, c5[-1].ts if c5 else None))
        return self.reason


def scripted_trade(entry_open, exp_close, decision="CALL", reason=None, notify=10, drop=None):
    cs = flat(120)
    fire = T0 + 50 * MIN                      # decision at 00:51:02 -> planned entry 00:53
    e, x = 53, 54
    cs[e] = Candle(cs[e].ts, entry_open, max(entry_open, 1.1) + 0.0001, min(entry_open, 1.1) - 0.0001, 1.1)
    cs[x] = Candle(cs[x].ts, 1.1, max(exp_close, 1.1) + 0.0001, min(exp_close, 1.1) - 0.0001, exp_close)
    if drop is not None:
        del cs[drop]
    ad = Scripted(fire, decision, reason)
    sim = Simulator(ds_of(cs), ad, SimConfig(notify_delay_s=notify))
    return sim.run(), ad


# ---- metrics ----------------------------------------------------------------------------------
def test_win_rate_formula_excludes_non_decided():
    assert M.win_rate(7, 3) == 70.0
    assert M.win_rate(0, 0) is None
    t = [type("T", (), dict(status=s, entry_time=T0 + i * MIN, asset="A", session="x", condition="y", payout=None))()
         for i, s in enumerate(["WIN"] * 3 + ["LOSS"] + ["DRAW"] * 5 + ["CANCELLED"] * 4 + ["UNVERIFIED"] * 6)]
    s = M.summarize(t)
    assert (s["wins"], s["losses"], s["draws"], s["cancelled"], s["unverified"]) == (3, 1, 5, 4, 6)
    assert s["win_rate_pct"] == 75.0 and s["signals"] == 19 and s["verified_trades"] == 9


def test_payout_math_and_breakeven():
    assert M.trade_pnl("WIN", 10, 0.85) == pytest.approx(8.5)
    assert M.trade_pnl("LOSS", 10, 0.85) == -10
    assert M.trade_pnl("DRAW", 10, 0.85) == 0 and M.trade_pnl("DRAW", 10, 0.85, draw_refund=False) == -10
    assert M.trade_pnl("CANCELLED", 10, None) == 0 and M.trade_pnl("UNVERIFIED", 10, None) == 0
    with pytest.raises(ValueError):
        M.trade_pnl("WIN", 1, None)            # an unknown payout is never guessed
    assert M.breakeven_win_rate(0.85) == pytest.approx(100 / 1.85)
    assert M.breakeven_win_rate(1.0) == 50.0
    # at the break-even win rate the net return is zero
    p = 0.8
    w = M.breakeven_win_rate(p) / 100 * 1000
    assert w * p - (1000 - w) == pytest.approx(0, abs=1e-9)


def test_actual_payout_only_when_known():
    mk = lambda pay: [type("T", (), dict(status="WIN", entry_time=T0, asset="A", session="s", condition="c", payout=pay))()]
    assert M.summarize(mk(None))["actual_payout"] is None
    assert M.summarize(mk(0.9))["actual_payout"]["net_return"] == pytest.approx(0.9)


def test_classify_and_drawdown():
    assert M.classify("CALL", 1.0, 1.1) == "WIN" and M.classify("CALL", 1.0, 0.9) == "LOSS"
    assert M.classify("PUT", 1.0, 0.9) == "WIN" and M.classify("PUT", 1.0, 1.1) == "LOSS"
    assert M.classify("CALL", 1.0, 1.0) == "DRAW" and M.classify("PUT", 1.2345, 1.2345) == "DRAW"
    assert M.max_drawdown([1, 1, -3, 2, -1]) == 3 and M.max_drawdown([1, 2]) == 0


# ---- simulator timing / outcomes -------------------------------------------------------------------------
def test_entry_and_expiry_calculation():
    (tr,), _ = scripted_trade(1.1000, 1.1010)
    assert tr.signal_time == T0 + 50 * MIN + 62 * timedelta(seconds=1)       # candle close + compute delay
    assert tr.entry_time == T0 + 53 * MIN                                     # first boundary >= signal + 60s
    assert tr.expiry_time == tr.entry_time + timedelta(seconds=120)
    assert tr.entry_price == 1.1000 and tr.expiry_price == 1.1010            # open of entry candle, close at expiry
    assert tr.status == "WIN"


@pytest.mark.parametrize("decision,exp,status", [("CALL", 1.1010, "WIN"), ("CALL", 1.0990, "LOSS"),
                                                 ("PUT", 1.0990, "WIN"), ("PUT", 1.1010, "LOSS"),
                                                 ("CALL", 1.1000, "DRAW"), ("PUT", 1.1000, "DRAW")])
def test_outcome_classification(decision, exp, status):
    (tr,), _ = scripted_trade(1.1000, exp, decision)
    assert tr.status == status


def test_cancelled_on_failed_revalidation_and_late_notice():
    (tr,), _ = scripted_trade(1.1, 1.101, reason="setup changed")
    assert tr.status == "CANCELLED" and "setup changed" in tr.reason and tr.expiry_price is None
    (tr,), _ = scripted_trade(1.1, 1.101, notify=119)                        # received after the planned entry
    assert tr.status == "CANCELLED" and "after planned entry" in tr.reason
    (tr,), _ = scripted_trade(1.1, 1.101, notify=100)
    assert tr.status == "WIN"


def test_missing_candle_is_unverified_not_guessed():
    (tr,), _ = scripted_trade(1.1, 1.101, drop=54)                           # expiry candle absent
    assert tr.status == "UNVERIFIED" and tr.expiry_price is None
    (tr,), _ = scripted_trade(1.1, 1.101, drop=53)                           # entry candle absent
    assert tr.status == "UNVERIFIED" and tr.entry_price is None


def test_no_future_candle_is_ever_visible():
    cs = walk(300)
    ad = Scripted(fire_at=cs[100].ts)
    Simulator(ds_of(cs), ad).run()
    assert len(ad.calls) > 100
    for kind, now, last1, last5 in ad.calls:
        assert last1 + MIN <= now                                              # newest 1m candle already closed
        if last5 is not None:
            assert last5 + timedelta(seconds=300) <= now                       # and the 5m candle too


@pytest.mark.parametrize("engine", ["trend", "breakout", "reversal", "time"])
def test_decisions_do_not_depend_on_future_data(engine):
    base = walk(500, seed=3)
    cut = 300
    wild = base[:cut] + [Candle(c.ts, c.open * 1.5, c.high * 1.9, c.low * 0.3, c.close * 0.6) for c in base[cut:]]
    wild = [c if i < cut else Candle(c.ts, c.open, max(c.open, c.close, c.high), min(c.open, c.close, c.low), c.close)
            for i, c in enumerate(wild)]
    mk = lambda cs: Simulator(ds_of(cs), SingleEngineAdapter(engine, min_strength=0.0, dedupe_s=0)).run(
        T0, base[cut].ts)
    a, b = mk(base), mk(wild)
    assert [(t.signal_time, t.decision, t.status, t.entry_price, t.expiry_price) for t in a] == \
           [(t.signal_time, t.decision, t.status, t.entry_price, t.expiry_price) for t in b]


def test_trades_are_chronological_and_dedupe_respected():
    cs = walk(600, seed=5)
    tr = Simulator(ds_of(cs), SingleEngineAdapter("trend", min_strength=0.0, dedupe_s=300)).run()
    assert tr and [t.entry_time for t in tr] == sorted(t.entry_time for t in tr)
    same = [t for t in tr if t.decision == tr[0].decision]
    assert all((b.signal_time - a.signal_time).total_seconds() >= 300 for a, b in zip(same, same[1:]))
    s = M.summarize(tr)
    assert s["signals"] == s["wins"] + s["losses"] + s["draws"] + s["cancelled"] + s["unverified"]
    assert sum(g["signals"] for g in s["by_asset"].values()) == s["signals"]
    assert sum(g["signals"] for g in s["by_session"].values()) == s["signals"]
    assert sum(g["signals"] for g in s["by_condition"].values()) == s["signals"]


# ---- data provenance ------------------------------------------------------------------------------
def test_dataset_rejects_bad_or_unlabelled_data():
    cs = walk(10)
    for bad in (dict(provider=""), dict(data_kind="forex-ish"), dict(payout=-1)):
        with pytest.raises(DataError):
            ds_of(cs, **bad)
    with pytest.raises(DataError):
        ds_of(cs + [cs[-1]])                                                    # duplicate
    with pytest.raises(DataError):
        ds_of([cs[1], cs[0]])                                                   # not chronological
    with pytest.raises(DataError):
        ds_of([Candle(T0.replace(tzinfo=None), 1, 1, 1, 1)])                    # naive time


def test_csv_loader_and_honest_labelling(tmp_path):
    cs = walk(30)
    (tmp_path / "A.csv").write_text("open_time,open,high,low,close\n" + "\n".join(
        f"{int(c.ts.timestamp())},{c.open},{c.high},{c.low},{c.close}" for c in cs))
    (tmp_path / "A.meta.json").write_text(json.dumps({"provider": "SomeFXProvider", "data_kind": "forex_spot", "asset": "EURUSD"}))
    d = load_csv_dataset(tmp_path / "A.csv", tmp_path / "A.meta.json")
    assert d.meta.n_candles == 30 and d.meta.describe()["is_quotex_otc"] is False
    (tmp_path / "B.meta.json").write_text(json.dumps({"provider": "x", "asset": "EURUSD"}))
    with pytest.raises(DataError):
        load_csv_dataset(tmp_path / "A.csv", tmp_path / "B.meta.json")


# ---- validation ----------------------------------------------------------------------------------
def test_tuning_never_reads_the_test_window():
    base = walk(900, seed=11)
    ds1 = ds_of(base)
    t0, t_split, t1 = split_times(ds1, 0.6)
    k = next(i for i, c in enumerate(base) if c.ts >= t_split)
    poisoned = base[:k] + [Candle(c.ts, 2.0, 2.5, 1.5, 1.9) for c in base[k:]]
    grid = {"min_strength": [0.0, 60.0]}
    a = tune_on_train(ds1, "trend", grid, t0, t_split)
    b = tune_on_train(ds_of(poisoned), "trend", grid, t0, t_split)
    assert a == b


def test_split_is_chronological_and_validated():
    ds = ds_of(walk(100))
    t0, ts, t1 = split_times(ds, 0.6)
    assert t0 < ts < t1
    with pytest.raises(ValueError):
        split_times(ds, 0.99)


# ---- command line ---------------------------------------------------------------------------------
def test_cli_refuses_without_data_or_provenance(tmp_path):
    assert cli_main(["--data-dir", str(tmp_path), "--out", str(tmp_path / "o")]) == 2
    assert not (tmp_path / "o").exists()
    (tmp_path / "X.csv").write_text("open_time,open,high,low,close\n")
    assert cli_main(["--data-dir", str(tmp_path), "--out", str(tmp_path / "o")]) == 2          # no meta file
    (tmp_path / "X.meta.json").write_text(json.dumps({"asset": "X"}))
    assert cli_main(["--data-dir", str(tmp_path), "--out", str(tmp_path / "o")]) == 2          # no provider/kind


def test_cli_end_to_end_writes_honest_reports(tmp_path):
    cs = walk(900, seed=21)
    (tmp_path / "S.csv").write_text("open_time,open,high,low,close\n" + "\n".join(
        f"{int(c.ts.timestamp())},{c.open},{c.high},{c.low},{c.close}" for c in cs))
    (tmp_path / "S.meta.json").write_text(json.dumps(
        {"provider": "synthetic-test-only", "data_kind": "other", "asset": "SYN", "notes": ["synthetic"]}))
    out = tmp_path / "rep"
    assert cli_main(["--data-dir", str(tmp_path), "--out", str(out), "--allow-small", "--folds", "2"]) == 0
    md = (out / "backtest_report.md").read_text()
    assert "Quotex OTC: NO" in md and "## Limitations" in md and "Master Signal Engine" in md
    js = json.loads((out / "backtest_results.json").read_text())
    assert set(js["results"]["SYN"]) == {"trend", "breakout", "reversal", "time", "master"}
    assert js["results"]["SYN"]["master"]["test_window"][0] > js["results"]["SYN"]["master"]["train_window"][0]
    assert (out / "test_trades.csv").exists()
