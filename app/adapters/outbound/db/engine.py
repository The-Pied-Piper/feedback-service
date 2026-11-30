"""Async SQLAlchemy engine and session factory; constructed once in the composition root."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.outbound.db.connection import LoginSource, connect_with_rotation, tls_context
from app.settings import Settings


def create_engine(settings: Settings, *, login: LoginSource | None = None) -> AsyncEngine:
    """The engine for `settings.database_url`, or, when a login source is given (the secret on
    AWS), for the database at `database_host`, `database_port` and `database_name`, over TLS
    with the server's certificate and host name checked."""
    if login is None:
        return _engine(settings, settings.database_url)
    if not settings.database_host or not settings.database_name:
        raise ValueError(
            "APP_DATABASE_SECRET_ARN needs APP_DATABASE_HOST and APP_DATABASE_NAME as well"
        )
    host, port, database = settings.database_host, settings.database_port, settings.database_name
    if "," in host or "/" in host:
        # asyncpg takes a comma-separated list of hosts, and any entry starting with "/" is a Unix
        # socket, which ignores the TLS settings. One host name only.
        raise ValueError("APP_DATABASE_HOST must be one host name, not a list or a socket path")
    context = tls_context()

    # The password is never in the URL (and so in no repr or log line): `connect` supplies it.
    url = URL.create(
        "postgresql+asyncpg",
        username=login.current().username,
        host=host,
        port=port,
        database=database,
    )
    return _engine(
        settings, url, partial(connect_with_rotation, login, host, port, database, context)
    )


def _engine(
    settings: Settings,
    url: str | URL,
    async_creator: Callable[[], Awaitable[asyncpg.Connection]] | None = None,
) -> AsyncEngine:
    return create_async_engine(
        url,
        async_creator=async_creator,
        echo=settings.database_echo,
        pool_pre_ping=True,
        # A failed statement must not carry a visitor's text into an exception message or log.
        hide_parameters=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
