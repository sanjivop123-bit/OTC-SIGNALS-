"""FastAPI application: health check and raw price-structure analysis (no trade signals)."""
from __future__ import annotations
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.http import build_async_client
from app.db.session import create_engine, create_session_factory
from app.price_action import Candle, analyze


class AnalyzeRequest(BaseModel):
    candles: list[Candle] = Field(min_length=1, max_length=2000)
    interval_sec: int = Field(60, ge=1)
    now: float | None = None  # epoch seconds; set it to drop the still-forming candle


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(level=cfg.log_level.upper())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.engine = create_engine(cfg)
        app.state.sessions = create_session_factory(app.state.engine)
        app.state.http = build_async_client(cfg)
        yield
        await app.state.http.aclose()
        await app.state.engine.dispose()

    app = FastAPI(title=cfg.app_name, lifespan=lifespan)

    @app.get("/health")
    async def health(request: Request):
        try:
            async with request.app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"ok": False, "database": False}, status_code=503)
        return {"ok": True, "database": True}

    @app.post("/analyze")
    async def analyze_route(body: AnalyzeRequest):
        return analyze(body.candles, now=body.now, interval_sec=body.interval_sec).to_dict()

    return app


app = create_app()
