"""Shared async HTTPX client factory (timeouts, pool limits, transport retries)."""
from __future__ import annotations

import httpx

from app.core.config import Settings


def build_async_client(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Create the one AsyncClient the app shares. Pass `transport` in tests (httpx.MockTransport)."""
    timeout = httpx.Timeout(settings.http_timeout_sec, connect=settings.http_connect_timeout_sec)
    limits = httpx.Limits(max_connections=settings.http_max_connections,
                          max_keepalive_connections=max(1, settings.http_max_connections // 2))
    if transport is None:
        transport = httpx.AsyncHTTPTransport(retries=settings.http_retries, limits=limits)
    return httpx.AsyncClient(timeout=timeout, transport=transport, follow_redirects=False)
