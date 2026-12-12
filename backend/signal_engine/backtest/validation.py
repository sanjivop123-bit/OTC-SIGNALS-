"""Chronological train/test split, train-only tuning, walk-forward folds, sensitivity."""
import itertools
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .adapters import make_adapter
from .data import Dataset
from .metrics import summarize
from .simulator import SimConfig, Simulator, Trade

SELECT_PAYOUT = "0.85"
MIN_TRAIN_TRADES = 30


def split_times(ds: Dataset, train_frac: float = 0.6) -> Tuple[datetime, datetime, datetime]:
    if not 0.2 <= train_frac <= 0.9:
        raise ValueError("train_frac must be between 0.2 and 0.9")
    t0 = ds.candles[0].ts
    t1 = ds.candles[-1].ts + timedelta(seconds=ds.meta.timeframe_s)
    return t0, t0 + (t1 - t0) * train_frac, t1


def run_window(ds: Dataset, engine: str, params: Dict[str, Any], t_from, t_to,
               cfg: Optional[SimConfig] = None) -> List[Trade]:
    """Fresh adapter per run so dedupe state never leaks between windows."""
    return Simulator(ds, make_adapter(engine, **params), cfg).run(t_from, t_to)


def grid_points(grid: Dict[str, Sequence[Any]]) -> List[Dict[str, Any]]:
    keys = sorted(grid)
    return [dict(zip(keys, v)) for v in itertools.product(*(grid[k] for k in keys))] or [{}]


def tune_on_train(ds: Dataset, engine: str, grid: Dict[str, Sequence[Any]], t0, t_split,
                  cfg: Optional[SimConfig] = None) -> Dict[str, Any]:
    """Evaluate every parameter set on the TRAIN window only. The test window is never read."""
    table = []
    for p in grid_points(grid):
        s = summarize(run_window(ds, engine, p, t0, t_split, cfg))
        sc = s["scenarios"][SELECT_PAYOUT]
        table.append({"params": p, "decided": s["wins"] + s["losses"], "win_rate_pct": s["win_rate_pct"],
                      "net_return": sc["net_return"], "max_drawdown": sc["max_drawdown"]})
    ok = [r for r in table if r["decided"] >= MIN_TRAIN_TRADES]
    best = max(ok, key=lambda r: r["net_return"])["params"] if ok else None
    return {"sensitivity": table, "selected": best,
            "note": None if best else f"fewer than {MIN_TRAIN_TRADES} decided train trades for every setting: "
                                      "no parameters selected, defaults used"}


def walk_forward(ds: Dataset, engine: str, params: Dict[str, Any], t_from, t_to, folds: int = 4,
                 cfg: Optional[SimConfig] = None) -> List[Dict[str, Any]]:
    """Consecutive out-of-sample windows with fixed (already chosen) parameters."""
    span = (t_to - t_from) / folds
    out = []
    for k in range(folds):
        a, b = t_from + span * k, t_from + span * (k + 1)
        s = summarize(run_window(ds, engine, params, a, b, cfg))
        sc = s["scenarios"][SELECT_PAYOUT]
        out.append({"fold": k + 1, "from": a.isoformat(), "to": b.isoformat(), "decided": s["wins"] + s["losses"],
                    "win_rate_pct": s["win_rate_pct"], "net_return_0.85": sc["net_return"],
                    "breakeven_0.85": sc["breakeven_win_rate_pct"]})
    return out


def validate_engine(ds: Dataset, engine: str, grid: Dict[str, Sequence[Any]], train_frac: float = 0.6,
                    folds: int = 4, cfg: Optional[SimConfig] = None) -> Dict[str, Any]:
    t0, t_split, t1 = split_times(ds, train_frac)
    tuned = tune_on_train(ds, engine, grid, t0, t_split, cfg)
    params = tuned["selected"] or {}
    train = run_window(ds, engine, params, t0, t_split, cfg)
    test = run_window(ds, engine, params, t_split, t1, cfg)          # evaluated once, after selection
    return {"engine": engine, "params_used": params, "train_window": [t0.isoformat(), t_split.isoformat()],
            "test_window": [t_split.isoformat(), t1.isoformat()], "tuning": tuned,
            "train_summary": summarize(train), "test_summary": summarize(test),
            "walk_forward": walk_forward(ds, engine, params, t_split, t1, folds, cfg),
            "test_trades": test}
