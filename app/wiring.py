"""Shared wiring: what the HTTP server (`main.py`) and the job runner (`worker.py`) both build.

There are two composition roots, one for each way the service is started, and both take their
database engine, clock and repositories from here, so a job and an endpoint use the same
repository code, and both read the database login the same way (from Secrets Manager on AWS,
through an outbound adapter; from `APP_DATABASE_URL` otherwise). Like `main.py`, this module
imports concretes only; put a repository or service that both a request and a job need on
`Wiring`.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.adapters.outbound.aws import DatabaseLoginReader, RotatingDatabaseLogin, SecretsClient
from app.adapters.outbound.clock import SystemClock
from app.adapters.outbound.db import SqlFeedbackStore, create_engine, create_session_factory
from app.adapters.outbound.id_generator import UuidGenerator
from app.settings import Settings


@dataclass(frozen=True)
class Wiring:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    clock: SystemClock
    ids: UuidGenerator
    feedback: SqlFeedbackStore

    async def dispose(self) -> None:
        await self.engine.dispose()


def build_wiring(settings: Settings, secrets: SecretsClient | None = None) -> Wiring:
    """Raises `DatabaseSecretError` when the database secret cannot be read: the start fails.
    It never falls back to `APP_DATABASE_URL` once `APP_DATABASE_SECRET_ARN` is set."""
    if settings.database_secret_arn is None:
        engine = create_engine(settings)
    else:
        # Read now, so a start that cannot read the secret fails; read again when the database
        # refuses the password (RDS rotates it), so a warm process needs no restart.
        login = RotatingDatabaseLogin(DatabaseLoginReader(secrets), settings.database_secret_arn)
        engine = create_engine(settings, login=login)
    session_factory = create_session_factory(engine)
    return Wiring(
        engine=engine,
        session_factory=session_factory,
        clock=SystemClock(),
        ids=UuidGenerator(),
        feedback=SqlFeedbackStore(session_factory),
    )
