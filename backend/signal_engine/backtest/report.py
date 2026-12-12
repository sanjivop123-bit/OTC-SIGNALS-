"""JSON / CSV / Markdown reports. Reports state exactly what was tested and what could not be."""
import csv
import json
from pathlib import Path
from typing import Any, Dict, List

from .adapters import DISPLAY

LIMITATIONS = [
    "Entry price is the OPEN of the planned entry 1-minute candle and expiry price is the CLOSE of the candle "
    "ending at expiry. A broker fills at a tick price inside the candle, so real results can differ.",
    "Historical results do not guarantee future results. Nothing here is financial advice.",
    "Payout rates are ASSUMPTIONS (80/85/90%) unless the dataset states the real payout; break-even win rates "
    "are listed for every assumption. Draws are modelled as a refunded stake.",
    "Win rate = wins / (wins + losses). Cancelled, unverified and draw outcomes are excluded from it.",
    "Results with fewer than 100 decided trades are flagged as statistically unreliable.",
    "Engine thresholds are untuned defaults unless a train-only tuning result is shown; the test window was "
    "evaluated only after parameters were fixed.",
    "A 70% win rate is a research target, never a goal the backtest is adjusted towards.",
]


def _pct(v):
    return "n/a" if v is None else f"{v:.1f}%"


def write_reports(out_dir, run: Dict[str, Any]) -> List[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = run["results"]                     # {asset: {engine: validate_engine output}}
    slim = {"data": run["data"], "settings": run["settings"], "limitations": LIMITATIONS,
            "results": {d: {e: {k: v for k, v in r.items() if k != "test_trades"} for e, r in er.items()}
                        for d, er in results.items()}}
    (out / "backtest_results.json").write_text(json.dumps(slim, indent=2, default=str))
    with (out / "test_trades.csv").open("w", newline="") as fh:
        w = None
        for er in results.values():
            for r in er.values():
                for t in r["test_trades"]:
                    row = t.row()
                    if w is None:
                        w = csv.DictWriter(fh, fieldnames=list(row))
                        w.writeheader()
                    w.writerow(row)
    L = ["# Backtest report", "", "## Data used"]
    for m in run["data"]:
        payout = m["payout"] if m["payout"] else "unknown (assumptions used)"
        L.append(f"- **{m['asset']}** | provider: {m['provider']} | kind: `{m['data_kind']}` "
                 f"(Quotex OTC: {'yes' if m['is_quotex_otc'] else 'NO'}) | {m['start']} -> {m['end']} | "
                 f"{m['n_candles']} candles | payout: {payout}")
        L += [f"  - note: {n}" for n in m["notes"]]
    L += ["", "## Validation method",
          f"- Chronological split: first {run['settings']['train_frac']:.0%} train, rest test.",
          "- Parameters chosen on the train window only; test window evaluated once; "
          f"{run['settings']['folds']} walk-forward folds inside the test window.", ""]
    for d, er in results.items():
        L.append(f"## Out-of-sample results: {d}")
        L.append("| Engine | Decided | Wins | Losses | Draws | Cancelled | Unverified | Win rate | 95% CI | "
                 "Break-even@85% | Net@85% (stake=1) | Max DD |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for e, r in er.items():
            s = r["test_summary"]
            sc = s["scenarios"]["0.85"]
            ci = s["wilson95_pct"]
            cis = "n/a" if ci is None else f"{ci[0]:.1f}-{ci[1]:.1f}%"
            L.append(f"| {DISPLAY[e]} | {s['wins'] + s['losses']} | {s['wins']} | {s['losses']} | {s['draws']} | "
                     f"{s['cancelled']} | {s['unverified']} | {_pct(s['win_rate_pct'])} | {cis} | "
                     f"{sc['breakeven_win_rate_pct']:.1f}% | {sc['net_return']:+.2f} | {sc['max_drawdown']:.2f} |")
        for e, r in er.items():
            s = r["test_summary"]
            if s["sample_warning"]:
                L.append(f"- {DISPLAY[e]}: {s['sample_warning']}")
            if r["tuning"]["note"]:
                L.append(f"- {DISPLAY[e]}: {r['tuning']['note']}")
        L.append("")
    L += ["## Limitations"] + [f"- {x}" for x in LIMITATIONS]
    (out / "backtest_report.md").write_text("\n".join(L) + "\n")
    return [out / "backtest_results.json", out / "test_trades.csv", out / "backtest_report.md"]
