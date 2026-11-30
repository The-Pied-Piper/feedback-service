"""The Lambda entry against a real Postgres: migrate a fresh database, then run and list.

Each test gets a database made for it and dropped after it, so nothing touches the dev database.
Skipped when no database is reachable. The tests are not async: the handler starts its own loop,
as AWS's runtime does.
"""

import asyncio
import logging
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.adapters.inbound.lambda_jobs import UnknownCommandError
from app.settings import Settings
from app.worker import lambda_handler


async def _admin(statement: str, url: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            rows = await connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return {row[0] for row in rows}
    finally:
        await engine.dispose()


@pytest.fixture
def fresh_database() -> Iterator[Settings]:
    admin_url = Settings().database_url
    name = f"test_{uuid4().hex}"
    try:
        asyncio.run(_admin(f'CREATE DATABASE "{name}"', admin_url))
    except OSError:
        pytest.skip("no database reachable")
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    # Only the settings handed to the handler name this database: the environment still names
    # the dev one, so a migration that read its own settings would change the wrong database.
    yield Settings(database_url=url)
    asyncio.run(_admin(f'DROP DATABASE "{name}" WITH (FORCE)', admin_url))


def test_migrate_then_run_due_jobs_then_list_feedback(fresh_database: Settings) -> None:
    url = fresh_database.database_url
    assert asyncio.run(_tables(url)) == set()

    migrated = lambda_handler({"command": "migrate"}, None, fresh_database)
    assert migrated["output"] == "migrations applied\n"
    assert {
        "job_runs",
        "bug_reports",
        "improvement_requests",
        "content_requests",
        "general_messages",
        "alembic_version",
    } <= asyncio.run(_tables(url))

    # Migrating again is a no-op: the schema is already current.
    assert lambda_handler({"command": "migrate"}, None, fresh_database)["exit_code"] == 0

    ran = lambda_handler({"command": "run-due-jobs"}, None, fresh_database)
    assert ran["output"] == "purge-old-feedback: ran\n"
    again = lambda_handler({"command": "run-due-jobs"}, None, fresh_database)
    assert again["output"] == "purge-old-feedback: not due\n"

    listed = lambda_handler({"command": "list-feedback"}, None, fresh_database)
    assert listed["output"] == "0 unreviewed\n"


def test_an_unknown_command_is_refused_before_the_database_is_touched(
    fresh_database: Settings,
) -> None:
    with pytest.raises(UnknownCommandError):
        lambda_handler({"command": "drop-everything"}, None, fresh_database)
    assert asyncio.run(_tables(fresh_database.database_url)) == set()


def test_migrate_leaves_the_process_logging_alone(fresh_database: Settings) -> None:
    """A warm function runs migrate and later jobs in one process: the loggers that exist, and the
    root's handlers, must come out of a migration as they went in."""
    existing = logging.getLogger("app.application.scheduling.due_job_runner")
    root = logging.getLogger()
    handlers = list(root.handlers)

    lambda_handler({"command": "migrate"}, None, fresh_database)

    assert not existing.disabled
    assert root.handlers == handlers
