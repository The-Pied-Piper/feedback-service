"""Async SQLAlchemy engine and session factory; constructed once in the composition root."""

from __future__ import annotations

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.settings import Settings


def create_engine(
    settings: Settings, *, username: str | None = None, password: str | None = None
) -> AsyncEngine:
    """The engine for `settings.database_url`, or, when a login is given (read from the secret on
    AWS), for the database at `database_host`, `database_port` and `database_name`, over TLS."""
    return create_async_engine(
        _url(settings, username, password),
        echo=settings.database_echo,
        pool_pre_ping=True,
        # A failed statement must not carry a visitor's text into an exception message or log.
        hide_parameters=True,
    )


def _url(settings: Settings, username: str | None, password: str | None) -> str | URL:
    if username is None and password is None:
        return settings.database_url
    if username is None or password is None:
        raise ValueError("A database login needs both a username and a password")
    if not settings.database_host or not settings.database_name:
        raise ValueError(
            "APP_DATABASE_SECRET_ARN needs APP_DATABASE_HOST and APP_DATABASE_NAME as well"
        )
    return URL.create(
        "postgresql+asyncpg",
        username=username,
        password=password,
        host=settings.database_host,
        port=settings.database_port,
        database=settings.database_name,
        # The database refuses a connection without TLS (rds.force_ssl); `require` also makes the
        # app refuse to fall back to a plain one. The server's certificate is not verified yet.
        query={"ssl": "require"},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
