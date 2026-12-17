"""Learning engine (shadow): records every confirmed setup - sent or not - with its features,
then fills in the real 2-minute result from candle data. It never sends anything and never
changes a signal decision. Data goes to the learn_setups table for later win-rate analysis."""
import asyncio
import datetime as dt
import logging
import time

from . import config

log = logging.getLogger("learn")
SCHEMA = ("CREATE TABLE IF NOT EXISTS learn_setups(asset TEXT, entry_ts BIGINT, direction TEXT, score REAL, "
          "engines TEXT, t5 TEXT, strong_solo INTEGER, status TEXT, ai_dir TEXT, ai_conf REAL, ai_secs REAL, "
          "created_ts BIGINT, hr INTEGER, payout REAL, entry_price REAL, expiry_price REAL, result TEXT, "
          "PRIMARY KEY(asset, entry_ts))")


async def init(db):
    try:
        await db.exec(SCHEMA)
    except Exception:  # noqa
        log.exception("learn init failed")


async def rec(db, asset, d, status, payout=None, ai=None):
    """Store one setup. Never raises."""
    try:
        ai = ai or {}
        await db.exec(
            "INSERT INTO learn_setups(asset,entry_ts,direction,score,engines,t5,strong_solo,status,ai_dir,ai_conf,"
            "ai_secs,created_ts,hr,payout) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            asset, int(d.entry_ts), d.direction, float(d.score), ",".join(d.passed), d.trend5,
            1 if d.strong_solo else 0, status, ai.get("dir"), ai.get("conf"), ai.get("secs"),
            int(time.time()), dt.datetime.utcnow().hour, payout)
    except Exception:  # noqa
        log.exception("learn rec failed")


async def loop(engine):
    """Fill in results of recorded setups once their 2-minute expiry has passed."""
    await init(engine.db)
    while True:
        await asyncio.sleep(30)
        try:
            rows = await engine.db.fetch(
                "SELECT asset, entry_ts, direction FROM learn_setups WHERE result IS NULL AND entry_ts<? "
                "ORDER BY entry_ts LIMIT 25", int(time.time()) - config.EXPIRY_SEC - 8)
            for r in rows:
                out = await engine.settle(r["asset"], r["direction"], r["entry_ts"], count=120)
                if out:
                    res = out[2]
                elif time.time() - r["entry_ts"] > 1800:
                    out, res = (None, None), "NODATA"
                else:
                    continue
                await engine.db.exec("UPDATE learn_setups SET entry_price=?, expiry_price=?, result=? WHERE asset=? AND entry_ts=?",
                                     out[0], out[1], res, r["asset"], r["entry_ts"])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa
            log.exception("learn loop failed")


def _wr(rows):
    w = sum(1 for r in rows if r["result"] == "WIN")
    n = sum(1 for r in rows if r["result"] in ("WIN", "LOSS"))
    return f"{w}/{n} = {100.0 * w / n:.1f}%" if n else "no data"


async def summary(db, hours=48):
    since = int(time.time()) - hours * 3600
    rows = await db.fetch("SELECT * FROM learn_setups WHERE created_ts>=?", since)
    done = [r for r in rows if r["result"] in ("WIN", "LOSS")]
    out = [f"LEARNING ENGINE (last {hours}h)", f"setups recorded: {len(rows)} | settled: {len(done)}", ""]

    def grp(title, key):
        out.append(title)
        for k in sorted({key(r) for r in done}):
            g = [r for r in done if key(r) == k]
            if len(g) >= 10:
                out.append(f"  {k}: {_wr(g)}")
    grp("By status:", lambda r: r["status"])
    grp("By engines:", lambda r: r["engines"])
    grp("By AI answer:", lambda r: "AI " + ("agrees" if r["ai_dir"] == r["direction"] else str(r["ai_dir"])))
    grp("By AI confidence:", lambda r: "conf>=" + str(int((r["ai_conf"] or 0) // 10 * 10)))
    grp("By score:", lambda r: "score " + str(int(r["score"] // 5 * 5)))
    out.append("(groups with fewer than 10 settled setups are hidden)")
    return "\n".join(out)[:3900]
