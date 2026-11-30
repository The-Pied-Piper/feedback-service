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


def create_engine(settings: Settings, url: str | URL | None = None) -> AsyncEngine:
    """The engine for `url`, or for `settings.database_url` when no URL is given."""
    return create_async_engine(
        settings.database_url if url is None else url,
        echo=settings.database_echo,
        pool_pre_ping=True,
        # A failed statement must not carry a visitor's text into an exception message or log.
        hide_parameters=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
