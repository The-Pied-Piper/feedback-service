"""Alembic environment: async engine driven by the application's Settings."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

from app.adapters.outbound.db import Base, create_engine
from app.settings import Settings

config = context.config
# The service runs the migrations itself (`AlembicMigrator`) by handing in the connection it
# already has: then its own logging is left alone and Settings are not read a second time.
handed_in_connection: Connection | None = config.attributes.get("connection")
if config.config_file_name is not None and handed_in_connection is None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=Settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_engine(Settings())
    async with engine.connect() as connection:
        await connection.run_sync(_run_migrations)
    await engine.dispose()


if handed_in_connection is not None:
    _run_migrations(handed_in_connection)
elif context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
