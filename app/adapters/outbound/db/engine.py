"""Async SQLAlchemy engine and session factory; constructed once in the composition root."""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Protocol

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.settings import Settings

# Amazon's certificate authority bundle for RDS (every region); see the README for where it came
# from, its checksum and how to refresh it.
RDS_CA_BUNDLE = Path(__file__).with_name("rds-global-bundle.pem")

_log = logging.getLogger(__name__)


class Login(Protocol):
    @property
    def username(self) -> str: ...

    @property
    def password(self) -> str: ...


class LoginSource(Protocol):
    """Where the database login comes from when it can change while the service runs (the
    secret RDS rotates). `current` is the login in use; `refresh` reads it again and returns
    the new one, or the same one when nothing changed."""

    def current(self) -> Login: ...

    def refresh(self) -> Login: ...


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


def tls_context(ca_bundle: Path = RDS_CA_BUNDLE) -> ssl.SSLContext:
    """Trusts only the given certificate authorities and checks the server's host name. (asyncpg's
    own `ssl=require` checks neither, so whoever answered at the address would get the password.)"""
    context = ssl.create_default_context(cafile=str(ca_bundle))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


async def connect_with_rotation(
    login: LoginSource, host: str, port: int, database: str, context: ssl.SSLContext
) -> asyncpg.Connection:
    """A new connection; a refused password is read again once, so a process that was started
    before the secret rotated keeps working without a restart."""
    current = login.current()
    try:
        return await _connect(current, host, port, database, context)
    except asyncpg.InvalidPasswordError as refused:
        fresh = await _refreshed(login)
        if fresh is None or fresh.password == current.password:
            raise refused from None
        _log.info("The database password changed in the secret; connecting with the new one")
        return await _connect(fresh, host, port, database, context)


async def _connect(
    login: Login, host: str, port: int, database: str, context: ssl.SSLContext
) -> asyncpg.Connection:
    return await asyncpg.connect(
        user=login.username,
        password=login.password,
        host=host,
        port=port,
        database=database,
        ssl=context,
    )


async def _refreshed(login: LoginSource) -> Login | None:
    """The login read again, off the event loop; None (logged) when it cannot be read."""
    try:
        return await asyncio.to_thread(login.refresh)
    except Exception as error:  # the source's own error says what failed and holds no secret
        _log.warning("The database password was refused and could not be read again: %s", error)
        return None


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
