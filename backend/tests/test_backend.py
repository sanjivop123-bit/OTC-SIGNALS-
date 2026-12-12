import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.http import build_async_client
from app.db import repository
from app.db.base import Base
from app.db.session import create_engine, create_session_factory
from app.main import create_app
from app.market_data.provider import InMemoryProvider, MarketDataError
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.formatting import format_analysis_summary
from tests.helpers import UP, build


def settings(tmp_path):
    return Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{tmp_path}/t.db")


def test_config():
    s = Settings(_env_file=None, database_url="postgres://u:p@h/d", admin_chat_ids="1, 2", telegram_bot_token="")
    assert s.database_url.startswith("postgresql+asyncpg://")
    assert s.admin_chat_ids == [1, 2] and s.telegram_bot_token is None


def test_api(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get("/health").json() == {"ok": True, "database": True}
        body = {"candles": [x.model_dump() for x in build(UP)]}
        r = client.post("/analyze", json=body)
        assert r.status_code == 200 and r.json()["candles_analysed"] == len(UP)
        assert "structure" in format_analysis_summary("X", r.json())
        assert client.post("/analyze", json={"candles": []}).status_code == 422


async def test_repository(tmp_path):
    engine = create_engine(settings(tmp_path))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with create_session_factory(engine)() as s:
        cs = build(UP)
        assert await repository.save_candles(s, "A", 60, cs) == len(cs)
        assert await repository.save_candles(s, "A", 60, cs) == 0
        assert await repository.load_candles(s, "A", 60, 3) == cs[-3:]
        assert (await repository.save_snapshot(s, "A", 60, cs[-1].ts, "range", "unknown", {})).id
    await engine.dispose()


async def test_provider():
    p = InMemoryProvider({("A", 60): build(UP)})
    assert await p.list_assets() == ["A"] and len(await p.get_candles("A", 60, 5)) == 5
    with pytest.raises(MarketDataError):
        await p.get_candles("B", 60, 5)


async def test_telegram_mocked(tmp_path):
    def handler(req):
        text = json.loads(req.content).get("text")
        return httpx.Response(200, json={"ok": True, "result": {"text": text}} if text else {"ok": False, "description": "bad"})

    async with build_async_client(settings(tmp_path), transport=httpx.MockTransport(handler)) as http:
        tg = TelegramClient("123:secret", http)
        assert (await tg.send_message(1, "hi"))["text"] == "hi"
        with pytest.raises(TelegramError) as e:
            await tg.get_me()
        assert "secret" not in str(e.value)
