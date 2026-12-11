"""Run the real Alembic migration on a throw-away SQLite file and check it creates/drops only pa_ tables."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).parents[1]


def alembic(db, *args):
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=60)


def tables(db):
    with sqlite3.connect(db) as con:
        return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def test_upgrade_check_downgrade(tmp_path):
    db = tmp_path / "m.db"
    with sqlite3.connect(db) as con:  # a legacy table that must survive untouched
        con.execute("create table signals (id integer)")
    up = alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    assert {"pa_candles", "pa_analysis_snapshots", "pa_alembic_version", "signals"} <= tables(db)
    chk = alembic(db, "check")
    assert chk.returncode == 0, chk.stdout + chk.stderr  # models and migration agree
    down = alembic(db, "downgrade", "base")
    assert down.returncode == 0, down.stderr
    left = tables(db)
    assert "signals" in left and not {"pa_candles", "pa_analysis_snapshots"} & left
