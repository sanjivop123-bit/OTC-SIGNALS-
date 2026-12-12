"""Export Quotex OTC 1-minute candles to CSV for backtesting. READ-ONLY: never places orders.

Run it on YOUR computer, where your session token lives:
    pip install git+https://github.com/A11ksa/API-Quotex.git
    set QX_SSID in your environment (or you will be asked; the input is hidden). It is never printed or saved.
    python -m tools.export_candles --all-open --limit 10 --count 2000 --out data

Run it again on later days: new candles are merged into the existing files, so history accumulates.
Unofficial API: using it is your decision and your risk; check Quotex's terms.
"""
import argparse
import asyncio
import csv
import getpass
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

TF = 60


def norm_ssid(v: str, demo: bool) -> str:
    v = v.strip().strip('"').strip("'").strip()
    if v and not v.startswith("42["):
        v = '42["authorization",{"session":"%s","isDemo":%d,"tournamentId":0}]' % (v, 1 if demo else 0)
    return v


def closed_rows(candles, now: int, tf: int = TF):
    """Keep only completed, well-formed, aligned candles; one per timestamp, sorted."""
    rows = {}
    for c in candles or []:
        t = int(c.timestamp.timestamp())
        o, h, lo, cl = float(c.open), float(c.high), float(c.low), float(c.close)
        if t % tf or lo <= 0 or h < max(o, cl) or lo > min(o, cl):
            continue
        if t + tf <= now:
            rows[t] = (t, o, h, lo, cl)
    return [rows[k] for k in sorted(rows)]


def merge(old, new):
    d = {r[0]: r for r in old}
    d.update({r[0]: r for r in new})
    return [d[k] for k in sorted(d)]


def read_csv(path: Path):
    if not path.exists():
        return []
    with path.open(newline="") as fh:
        return [(int(r["open_time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]))
                for r in csv.DictReader(fh)]


def write_csv(path: Path, rows) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["open_time", "open", "high", "low", "close"])
        w.writerows(rows)


def write_meta(path: Path, asset: str, payout, rows) -> None:
    frac = None
    if payout:
        frac = payout / 100 if payout > 1.5 else payout
    first = datetime.fromtimestamp(rows[0][0], tz=timezone.utc).isoformat()
    last = datetime.fromtimestamp(rows[-1][0], tz=timezone.utc).isoformat()
    path.write_text(json.dumps({
        "provider": "Quotex via unofficial API-Quotex library (own account session)",
        "data_kind": "quotex_otc", "asset": asset, "timeframe_s": TF, "payout": frac,
        "notes": ["payout was read at export time; it is NOT the historical payout of each trade",
                  f"exported {datetime.now(timezone.utc).isoformat()}; candles {first} to {last}",
                  "candle gaps are kept as gaps; nothing was filled in"]}, indent=2))


async def fetch(client, sym: str, count: int):
    now = int(time.time())
    raw = await asyncio.wait_for(client.get_candles(sym, TF, count), 30)
    rows = closed_rows(raw, now)
    if (not rows or rows[-1][0] < (now // TF) * TF - 2 * TF) and hasattr(client, "_request_candles"):
        now = int(time.time())
        rows = closed_rows(await asyncio.wait_for(client._request_candles(sym, TF, count, None), 40), now)
    return rows


async def run(a) -> int:
    from api_quotex import AsyncQuotexClient
    demo = os.environ.get("QX_DEMO", "1") != "0"
    token = os.environ.get("QX_SSID") or getpass.getpass("QX_SSID (hidden): ")
    client = AsyncQuotexClient(ssid=norm_ssid(token, demo), is_demo=demo, auto_reconnect=False)
    if not await asyncio.wait_for(client.connect(), 90):
        print("Could not connect: the session token is probably expired.", file=sys.stderr)
        return 2
    info = await asyncio.wait_for(client.get_available_assets(), 45)
    otc = {s: i for s, i in info.items() if str(s).lower().endswith("_otc") and i.get("is_otc")}
    if a.assets:
        syms = [s.strip() for s in a.assets.split(",") if s.strip() in otc]
    else:
        syms = sorted(s for s, i in otc.items() if i.get("is_open"))[:a.limit]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for sym in syms:
        try:
            rows = await fetch(client, sym, a.count)
        except Exception as e:
            print(f"{sym}: failed ({type(e).__name__})", file=sys.stderr)
            continue
        merged = merge(read_csv(out / f"{sym}.csv"), rows)
        if not merged:
            print(f"{sym}: no candles returned")
            continue
        write_csv(out / f"{sym}.csv", merged)
        write_meta(out / f"{sym}.meta.json", sym, otc[sym].get("payout"), merged)
        print(f"{sym}: fetched {len(rows)}, file now has {len(merged)} candles")
        await asyncio.sleep(1)
    try:
        await client.disconnect()
    except Exception:
        pass
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--assets", help="comma separated symbols, e.g. EURUSD_otc,GBPUSD_otc")
    ap.add_argument("--all-open", action="store_true")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--count", type=int, default=2000)
    a = ap.parse_args(argv)
    if not a.assets and not a.all_open:
        print("Choose --assets A,B or --all-open", file=sys.stderr)
        return 2
    return asyncio.run(run(a))


if __name__ == "__main__":
    raise SystemExit(main())
