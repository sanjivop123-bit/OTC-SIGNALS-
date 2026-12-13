"""Read-only Quotex market data via API-Quotex (AsyncQuotexClient). NEVER places orders."""
import asyncio
import logging
import time
from typing import Dict, List, Optional
from . import config

log = logging.getLogger("market")


def _connected(client) -> bool:
    v = getattr(client, "is_connected", False)
    try:
        return bool(v() if callable(v) else v)
    except Exception:
        return False


def ohlc_row(t, c) -> dict:
    """Quotex sends history candles as [time, open, close, high, low] but API-Quotex reads them as
    [time, open, low, high, close], so close and low arrive swapped. close < low shows that case."""
    o, h, l, cl = float(c.open), float(c.high), float(c.low), float(c.close)
    if cl < l:
        l, cl = cl, l
    return {"t": t, "o": o, "h": h, "l": l, "c": cl}


class QuotexFeed:
    def __init__(self, on_error=None):
        self.client = None
        self.assets: Dict[str, dict] = {}
        self.assets_ts = 0.0
        self.last_error = ""
        self.last_ok = 0.0
        self.on_error = on_error
        self._stop = False
        self.ssid = config.QX_SSID
        self.on_new_ssid = None   # async callback(ssid): persist a session renewed by auto-login
        self._last_login = 0.0
        self.kick = asyncio.Event()
        self._htf = {}   # (sym, tf, count) -> (bucket, rows): 5M/15M closed candles only change once per bucket

    @property
    def connected(self) -> bool:
        return self.client is not None and _connected(self.client)

    async def _connect_once(self) -> bool:
        if not self.ssid:
            self.last_error = "QX_SSID not set"
            return False
        from api_quotex import AsyncQuotexClient  # library from https://github.com/A11ksa/API-Quotex
        if self.client is not None:
            try:
                await asyncio.wait_for(self.client.disconnect(), 15)
            except Exception:
                pass
        self.client = AsyncQuotexClient(ssid=self.ssid, is_demo=config.QX_DEMO, auto_reconnect=True)
        if not getattr(QuotexFeed, "_sink", False):   # show the library's own warnings/errors (never the SSID)
            import sys
            from loguru import logger as _lg
            _lg.add(sys.stderr, level="WARNING", filter=lambda r: "42[" not in r["message"] and "session" not in r["message"].lower())
            QuotexFeed._sink = True
        try:
            ok = await asyncio.wait_for(self.client.connect(), 90)
        except Exception as e:  # noqa
            if type(e).__name__ == "AuthenticationError":
                await self._auto_login()
            raise
        if not ok:
            self.last_error = "Quotex session token expired. Admin: send /token NEW_TOKEN to the bot."
            await self._auto_login()
        return bool(ok)

    async def _auto_login(self) -> bool:
        """Optional: QX_EMAIL + QX_PASSWORD set -> fetch a fresh session (max once per 30 min). Never logs credentials."""
        import os
        email, pwd = os.getenv("QX_EMAIL", "").strip(), os.getenv("QX_PASSWORD", "")
        if not (email and pwd):
            log.warning("Quotex auto-login skipped: QX_EMAIL / QX_PASSWORD missing or empty in Render env")
            return False
        if time.time() - self._last_login < 1800:
            log.info("Quotex auto-login skipped: tried less than 30 min ago")
            return False
        self._last_login = time.time()
        log.info("Quotex auto-login: trying now")
        try:
            from api_quotex.login import get_ssid
            ok, data = await asyncio.wait_for(get_ssid(email=email, password=pwd, is_demo=config.QX_DEMO), 240)
            ssid = config._norm_ssid(str((data or {}).get("ssid") or "")) if ok else ""
        except Exception as e:  # noqa
            self.last_error = "Auto-login failed (%s). Admin: send /token NEW_TOKEN to the bot." % type(e).__name__
            log.warning("Quotex auto-login failed: %s", type(e).__name__)
            return False
        if not ssid:
            self.last_error = "Auto-login got no session (captcha/PIN?). Admin: send /token NEW_TOKEN to the bot."
            return False
        self.ssid = ssid
        log.info("Quotex auto-login OK - new session")
        if self.on_new_ssid:
            try:
                await self.on_new_ssid(ssid)
            except Exception as e:  # noqa
                log.warning("persist new ssid failed: %s", type(e).__name__)
        return True

    async def supervise(self):
        """Connect, then keep the session healthy; reconnect with exponential backoff."""
        delay = 5
        while not self._stop:
            try:
                if not self.ssid:      # config problem, not a feed error: no retry storm, no alert spam
                    self.last_error = "QX_SSID not set"
                    try:
                        await asyncio.wait_for(self.kick.wait(), 60)
                    except asyncio.TimeoutError:
                        pass
                    self.kick.clear()
                    continue
                if not self.connected:
                    log.info("Connecting to Quotex ...")
                    if await self._connect_once():
                        log.info("Quotex connected")
                        delay = 5
                        await self.refresh_assets(force=True)
                    else:
                        raise RuntimeError(self.last_error or "connect failed")
                else:
                    await self.refresh_assets()
                await asyncio.sleep(15)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("Quotex feed problem: %s (retry in %ss)", self.last_error, delay)
                if self.on_error:
                    await self.on_error("quotex", self.last_error)
                try:
                    await asyncio.wait_for(self.kick.wait(), delay)
                    delay = 5
                except asyncio.TimeoutError:
                    delay = min(delay * 2, 300)
                self.kick.clear()

    def set_ssid(self, ssid: str):
        """Hot-swap the session token and reconnect immediately."""
        self.ssid = ssid
        old, self.client = self.client, None
        if old is not None:
            async def _drop():
                try:
                    await asyncio.wait_for(old.disconnect(), 10)
                except Exception:
                    pass
            asyncio.get_event_loop().create_task(_drop())
        self.kick.set()

    async def refresh_assets(self, force=False):
        if not force and time.time() - self.assets_ts < 60:
            return
        raw = await asyncio.wait_for(self.client.get_available_assets(), 45)
        otc = {}
        for sym, info in raw.items():
            if str(sym).lower().endswith("_otc") and info.get("is_otc"):
                otc[sym] = {"open": bool(info.get("is_open")), "payout": info.get("payout") or 0, "name": str(info.get("name") or sym)}
        if otc:
            self.assets, self.assets_ts = otc, time.time()

    def tradable(self) -> List[str]:
        return sorted(s for s, i in self.assets.items() if i["open"] and i["payout"] > 0)

    def name(self, sym) -> str:
        """Quotex's own display name for the asset (as shown on the platform)."""
        return (self.assets.get(sym) or {}).get("name") or sym

    def payout(self, sym) -> Optional[float]:
        i = self.assets.get(sym)
        return float(i["payout"]) if i else None

    @staticmethod
    def _rows(candles, tf, now):
        rows = {}
        for c in candles or []:
            t = int(c.timestamp.timestamp())
            if t + tf <= now:  # drop the still-forming candle -> no look-ahead
                rows[t] = ohlc_row(t, c)
        return [rows[k] for k in sorted(rows)]

    async def candles(self, sym: str, tf: int, count: int, max_age_candles: int = 1) -> List[dict]:
        """Closed candles only. Returns [] when data is stale/missing (caller must skip)."""
        def fresh(rows, now):
            return bool(rows) and rows[-1]["t"] >= (now // tf) * tf - tf * max_age_candles
        if tf >= 300:   # reuse 5M/15M candles within the same bucket -> far fewer requests per scan
            hit = self._htf.get((sym, tf, count))
            if hit and hit[0] == int(time.time()) // tf:
                return hit[1]
        now = int(time.time())
        try:
            raw = await asyncio.wait_for(self.client.get_candles(sym, tf, count), 12)
        except asyncio.TimeoutError:   # one fast retry instead of failing the whole asset
            raw = await asyncio.wait_for(self.client.get_candles(sym, tf, count), 12)
        rows = self._rows(raw, tf, now)
        if not fresh(rows, now) and hasattr(self.client, "_request_candles"):
            # cache may be stale: force one network request
            now = int(time.time())
            fetched = await asyncio.wait_for(self.client._request_candles(sym, tf, count, None), 15)
            rows = self._rows(fetched, tf, now)
        if fresh(rows, int(time.time())):
            self.last_ok = time.time()
            if tf >= 300 and rows[-1]["t"] == (now // tf) * tf - tf:
                self._htf[(sym, tf, count)] = (now // tf, rows)
            return rows
        return []

    async def history(self, sym: str, tf: int, count: int) -> List[dict]:
        now = int(time.time())
        return self._rows(await asyncio.wait_for(self.client.get_candles(sym, tf, count), 60), tf, now)

    async def fresh_history(self, sym: str, tf: int, count: int) -> List[dict]:
        """Closed candles straight from the broker (bypasses the library cache, which can be stale)."""
        now = int(time.time())
        rows: List[dict] = []
        if hasattr(self.client, "_request_candles"):
            try:
                rows = self._rows(await asyncio.wait_for(self.client._request_candles(sym, tf, count, None), 40), tf, now)
            except Exception as ex:  # noqa
                log.debug("fresh_history network request failed: %s", ex)
        if not rows:
            rows = await self.history(sym, tf, count)
        return rows

    async def close(self):
        self._stop = True
        if self.client:
            try:
                await asyncio.wait_for(self.client.disconnect(), 10)
            except Exception:
                pass
