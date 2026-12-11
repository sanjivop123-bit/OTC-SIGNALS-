"""Application settings (pydantic-settings). Secrets are SecretStr and never logged."""
from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./otc_pa.db"


def normalize_database_url(url: str | None) -> str:
    """Map Render/Heroku style URLs to SQLAlchemy async URLs; empty -> local SQLite default."""
    url = (url or "").strip()
    if not url:
        return DEFAULT_DATABASE_URL
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "OTC Signal Bot - Price Action Backend"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = DEFAULT_DATABASE_URL
    db_echo: bool = False

    telegram_bot_token: SecretStr | None = None
    admin_chat_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)

    http_timeout_sec: float = Field(10.0, gt=0)
    http_connect_timeout_sec: float = Field(5.0, gt=0)
    http_max_connections: int = Field(20, ge=1)
    http_retries: int = Field(2, ge=0, le=10)

    timeframe_sec: int = Field(60, ge=1)
    min_candles: int = Field(30, ge=5)

    @field_validator("database_url", mode="before")
    @classmethod
    def _db_url(cls, v):
        return normalize_database_url(v)

    @field_validator("admin_chat_ids", mode="before")
    @classmethod
    def _admin_ids(cls, v):
        if v is None or v == "":
            return []
        if isinstance(v, (list, tuple)):
            return [int(x) for x in v]
        if isinstance(v, int):
            return [v]
        return [int(x) for x in str(v).replace(";", ",").split(",") if x.strip()]

    @field_validator("telegram_bot_token", mode="before")
    @classmethod
    def _empty_token(cls, v):
        return None if v in ("", None) else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
