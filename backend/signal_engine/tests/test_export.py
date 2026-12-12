"""Tests for the pure parts of tools/export_candles.py (no network, no token)."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from backtest.data import load_csv_dataset
from tools.export_candles import closed_rows, merge, norm_ssid, read_csv, write_csv, write_meta

T = 1796000040   # a multiple of 60


def c(t, o=1.1, h=1.2, lo=1.0, cl=1.15):
    return NS(timestamp=datetime.fromtimestamp(t, tz=timezone.utc), open=o, high=h, low=lo, close=cl)


def test_closed_rows_drops_forming_malformed_duplicate_and_misaligned():
    now = T + 3 * 60 + 30
    raw = [c(T + 120), c(T), c(T), c(T + 60, h=0.5), c(T + 61), c(T + 180)]   # last one still forming
    rows = closed_rows(raw, now)
    assert [r[0] for r in rows] == [T, T + 120]


def test_merge_accumulates_and_keeps_sorted_unique():
    a = [(T, 1, 2, 1, 2), (T + 60, 1, 2, 1, 2)]
    b = [(T + 60, 9, 9, 9, 9), (T + 120, 1, 2, 1, 2)]
    m = merge(a, b)
    assert [r[0] for r in m] == [T, T + 60, T + 120] and m[1][1] == 9


def test_files_load_in_backtester_with_honest_label(tmp_path):
    rows = [(T + 60 * i, 1.1, 1.2, 1.0, 1.1) for i in range(5)]
    write_csv(tmp_path / "X_otc.csv", rows)
    assert read_csv(tmp_path / "X_otc.csv") == rows
    write_meta(tmp_path / "X_otc.meta.json", "X_otc", 85, rows)
    meta = json.loads((tmp_path / "X_otc.meta.json").read_text())
    assert meta["data_kind"] == "quotex_otc" and meta["payout"] == 0.85
    assert any("export time" in n for n in meta["notes"])
    ds = load_csv_dataset(tmp_path / "X_otc.csv", tmp_path / "X_otc.meta.json")
    assert ds.meta.n_candles == 5 and ds.meta.describe()["is_quotex_otc"] is True


def test_ssid_normalisation_wraps_bare_token_only():
    assert norm_ssid("abc", True).startswith('42["authorization"')
    assert norm_ssid('42["authorization",{}]', True) == '42["authorization",{}]'
