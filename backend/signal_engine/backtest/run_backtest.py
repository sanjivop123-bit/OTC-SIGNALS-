"""Command line runner. Folder holds pairs NAME.csv + NAME.meta.json (see README_BACKTEST.md). Real data only."""
import argparse
import sys
from pathlib import Path

from .adapters import DISPLAY
from .data import DataError, load_csv_dataset
from .report import write_reports
from .validation import validate_engine

MIN_CANDLES = 2000
STRENGTH = {"min_strength": [55.0, 65.0, 75.0]}
GRIDS = {"master": {"min_score": [55.0, 60.0, 70.0], "min_confirmations": [2, 3]},
         "trend": STRENGTH, "breakout": STRENGTH, "reversal": STRENGTH, "time": STRENGTH}


def warn(msg: str) -> None:
    print(msg, file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--train-frac", type=float, default=0.6)
    ap.add_argument("--folds", type=int, default=4)
    ap.add_argument("--allow-small", action="store_true", help="allow fewer than 2000 candles (unreliable)")
    a = ap.parse_args(argv)
    files = sorted(Path(a.data_dir).glob("*.csv"))
    if not files:
        warn("No data files found. Nothing was run and nothing was invented.")
        return 2
    run = {"data": [], "results": {}, "settings": {"train_frac": a.train_frac, "folds": a.folds}}
    for p in files:
        meta = p.with_suffix(".meta.json")
        if not meta.exists():
            warn(f"Skipped {p.name}: missing {meta.name} (provider and data_kind are mandatory)")
            continue
        try:
            ds = load_csv_dataset(p, meta)
        except DataError as e:
            warn(f"Rejected {p.name}: {e}")
            continue
        if ds.meta.n_candles < MIN_CANDLES and not a.allow_small:
            warn(f"Skipped {p.name}: only {ds.meta.n_candles} candles (minimum {MIN_CANDLES})")
            continue
        run["data"].append(ds.meta.describe())
        run["results"][ds.meta.asset] = {e: validate_engine(ds, e, GRIDS[e], a.train_frac, a.folds) for e in DISPLAY}
    if not run["results"]:
        warn("No usable data. No report written.")
        return 2
    for path in write_reports(a.out, run):
        print("wrote", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
