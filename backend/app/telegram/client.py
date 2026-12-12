"""Telegram Bot API foundation on top of the shared async HTTPX client.
Only sending/identity calls; no polling loop yet (the legacy bot keeps handling Telegram until Part 5).
The token is only used to build the request URL and is never logged or put into exception text."""
from __future__ import annotations

import logging

import httpx
from pydantic import SecretStr

log = logging.getLogger(__name__)
# httpx logs full request URLs at INFO, which would expose the bot token
logging.getLogger("httpx").setLevel(logging.WARNING)
API_BASE = "https://api.telegram.org"


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: SecretStr | str | None, http: httpx.AsyncClient, base_url: str = API_BASE):
        raw = token.get_secret_value() if isinstance(token, SecretStr) else (token or "")
        if not raw:
            raise TelegramError("Telegram bot token is not configured")
        self._token = raw
        self._http = http
        self._base = base_url.rstrip("/")

    async def _call(self, method: str, payload: dict | None = None) -> dict:
        url = f"{self._base}/bot{self._token}/{method}"
        try:
            resp = await self._http.post(url, json=payload or {})
        except httpx.HTTPError as exc:
            raise TelegramError(f"{method}: network error ({type(exc).__name__})") from None
        try:
            data = resp.json()
        except ValueError:
            raise TelegramError(f"{method}: invalid response (HTTP {resp.status_code})") from None
        if resp.status_code != 200 or not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'HTTP %d' % resp.status_code)}")
        return data["result"]

    async def get_me(self) -> dict:
        return await self._call("getMe")

    async def send_message(self, chat_id: int | str, text: str, *, parse_mode: str | None = None,
                           disable_notification: bool = False) -> dict:
        payload: dict = {"chat_id": chat_id, "text": text, "disable_notification": disable_notification}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        return await self._call("sendMessage", payload)
