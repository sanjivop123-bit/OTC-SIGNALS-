import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db import models  # noqa: F401  (registers tables)
from app.db.base import Base

url = get_settings().database_url


def only_pa(obj, name, type_, reflected, compare_to):
    # never touch the legacy bot's tables in a shared database
    return not (type_ == "table" and not name.startswith("pa_"))


def run(connection=None):
    kwargs = {"connection": connection} if connection else {"url": url, "literal_binds": True}
    context.configure(target_metadata=Base.metadata, include_object=only_pa,
                      version_table="pa_alembic_version", **kwargs)
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        await conn.run_sync(run)
    await engine.dispose()


if context.is_offline_mode():
    run()
else:
    asyncio.run(online())
