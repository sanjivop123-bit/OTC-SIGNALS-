"""PostgreSQL (asyncpg, pooled) when DATABASE_URL is set, otherwise SQLite fallback. Versioned migrations."""
import asyncio
import json
import sqlite3
import time
from . import config

PG_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users(chat_id BIGINT PRIMARY KEY, username TEXT, subscribed BOOLEAN DEFAULT TRUE,
       banned BOOLEAN DEFAULT FALSE, created_ts BIGINT)""",
    "CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)",
    """CREATE TABLE IF NOT EXISTS signals(id BIGSERIAL PRIMARY KEY, asset TEXT, direction TEXT, score INT, created_ts BIGINT,
       entry_ts BIGINT, expiry_ts BIGINT, signal_price DOUBLE PRECISION, entry_price DOUBLE PRECISION,
       expiry_price DOUBLE PRECISION, result TEXT, payout DOUBLE PRECISION, analysis TEXT, msgs TEXT)""",
    "CREATE TABLE IF NOT EXISTS errors(id BIGSERIAL PRIMARY KEY, ts BIGINT, source TEXT, message TEXT)",
    "CREATE TABLE IF NOT EXISTS backtests(id BIGSERIAL PRIMARY KEY, ts BIGINT, asset TEXT, report TEXT)",
]
LITE_SCHEMA = [s.replace("BIGSERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT").replace("DOUBLE PRECISION", "REAL")
               .replace("BOOLEAN DEFAULT TRUE", "INTEGER DEFAULT 1").replace("BOOLEAN DEFAULT FALSE", "INTEGER DEFAULT 0")
               .replace("BIGINT", "INTEGER") for s in PG_SCHEMA]
MIGRATIONS = [(1, None)]  # version 1 == base schema above; append (n, [sql,...]) for future changes


class DB:
    def __init__(self):
        self.pg = bool(config.DATABASE_URL)
        self.pool = None
        self.lite = None
        self.lock = None

    async def init(self):
        self.lock = asyncio.Lock()
        schema = PG_SCHEMA if self.pg else LITE_SCHEMA
        if self.pg:
            import asyncpg
            self.pool = await asyncpg.create_pool(config.DATABASE_URL, min_size=1, max_size=5, command_timeout=30)
        else:
            self.lite = sqlite3.connect("otc_signals.db", check_same_thread=False)
            self.lite.row_factory = sqlite3.Row
        for s in schema:
            await self.exec(s)
        await self.exec("CREATE TABLE IF NOT EXISTS schema_version(v INTEGER)")
        if not await self.fetch("SELECT v FROM schema_version"):
            await self.exec("INSERT INTO schema_version(v) VALUES(?)", 1)

    def _q(self, q):
        if not self.pg:
            return q
        i, out = 0, []
        for ch in q:
            if ch == "?":
                i += 1
                out.append(f"${i}")
            else:
                out.append(ch)
        return "".join(out)

    async def exec(self, q, *a):
        if self.pg:
            async with self.pool.acquire() as c:
                return await c.execute(self._q(q), *a)
        async with self.lock:
            def f():
                cur = self.lite.execute(q, a)
                self.lite.commit()
                return cur.lastrowid
            return await asyncio.to_thread(f)

    async def fetch(self, q, *a):
        if self.pg:
            async with self.pool.acquire() as c:
                return [dict(r) for r in await c.fetch(self._q(q), *a)]
        async with self.lock:
            return await asyncio.to_thread(lambda: [dict(r) for r in self.lite.execute(q, a).fetchall()])

    # ---- domain helpers ----
    async def upsert_user(self, chat_id, username, subscribed=True):
        if await self.fetch("SELECT chat_id FROM users WHERE chat_id=?", chat_id):
            await self.exec("UPDATE users SET subscribed=?, username=? WHERE chat_id=?", subscribed if self.pg else int(subscribed), username, chat_id)
        else:
            await self.exec("INSERT INTO users(chat_id,username,subscribed,banned,created_ts) VALUES(?,?,?,?,?)",
                            chat_id, username, subscribed if self.pg else int(subscribed), False if self.pg else 0, int(time.time()))

    async def set_ban(self, chat_id, banned):
        await self.exec("UPDATE users SET banned=? WHERE chat_id=?", banned if self.pg else int(banned), chat_id)

    async def recipients(self):
        ids = [r["chat_id"] for r in await self.fetch("SELECT chat_id FROM users WHERE subscribed=? AND banned=?",
                                                      True if self.pg else 1, False if self.pg else 0)]
        for a in config.ADMINS:   # admins always receive signals (SQLite is wiped on every Render redeploy)
            if a not in ids:
                ids.append(a)
        return ids

    async def user_count(self):
        return (await self.fetch("SELECT COUNT(*) AS n FROM users"))[0]["n"]

    async def get_setting(self, k, default=None):
        r = await self.fetch("SELECT v FROM settings WHERE k=?", k)
        return r[0]["v"] if r else default

    async def set_setting(self, k, v):
        if await self.fetch("SELECT k FROM settings WHERE k=?", k):
            await self.exec("UPDATE settings SET v=? WHERE k=?", v, k)
        else:
            await self.exec("INSERT INTO settings(k,v) VALUES(?,?)", k, v)

    async def add_signal(self, s: dict) -> int:
        q = ("INSERT INTO signals(asset,direction,score,created_ts,entry_ts,expiry_ts,signal_price,payout,analysis,msgs) "
             "VALUES(?,?,?,?,?,?,?,?,?,?)")
        args = (s["asset"], s["direction"], s["score"], s["created_ts"], s["entry_ts"], s["expiry_ts"],
                s["signal_price"], s.get("payout"), json.dumps(s.get("analysis", {})), "[]")
        if self.pg:
            async with self.pool.acquire() as c:
                return await c.fetchval(self._q(q) + " RETURNING id", *args)
        return await self.exec(q, *args)

    async def set_msgs(self, sid, msgs):
        await self.exec("UPDATE signals SET msgs=? WHERE id=?", json.dumps(msgs), sid)

    async def set_result(self, sid, entry_price, expiry_price, result):
        await self.exec("UPDATE signals SET entry_price=?, expiry_price=?, result=? WHERE id=?", entry_price, expiry_price, result, sid)

    async def pending(self):
        return await self.fetch("SELECT * FROM signals WHERE result IS NULL AND expiry_ts<?", int(time.time()) - 5)

    async def recent(self, n=10):
        return await self.fetch("SELECT * FROM signals ORDER BY id DESC LIMIT ?", n)

    async def stats(self, since_ts=0):
        rows = await self.fetch("SELECT result, COUNT(*) AS n FROM signals WHERE created_ts>=? AND result IS NOT NULL GROUP BY result", since_ts)
        return {r["result"]: r["n"] for r in rows}

    async def last_results(self, n=5):
        return [r["result"] for r in await self.fetch(
            "SELECT result FROM signals WHERE result IN ('WIN','LOSS','DRAW') ORDER BY id DESC LIMIT ?", n)]

    async def log_error(self, source, message):
        try:
            await self.exec("INSERT INTO errors(ts,source,message) VALUES(?,?,?)", int(time.time()), source, str(message)[:500])
        except Exception:
            pass

    async def save_backtest(self, asset, report):
        await self.exec("INSERT INTO backtests(ts,asset,report) VALUES(?,?,?)", int(time.time()), asset, report)
