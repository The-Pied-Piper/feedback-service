"""Runs the Alembic migrations (`alembic upgrade head`) from inside the service.

The same migrations and the same `migrations/env.py` the command line uses, so the database is
changed one way only. The composition root hands in its engine; the upgrade runs on a connection
from it, in one transaction, and `migrations/env.py` uses that connection instead of reading
settings and starting an engine of its own.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

# app/adapters/outbound/db/migrator.py -> the directory that holds alembic.ini and migrations/.
_ROOT = Path(__file__).resolve().parents[4]


class AlembicMigrator:
    def __init__(self, engine: AsyncEngine, root: Path = _ROOT) -> None:
        self._engine = engine
        self._root = root

    def _upgrade(self, connection: Connection) -> None:
        config = Config(str(self._root / "alembic.ini"))
        # alembic.ini names these relative to the working directory; a function's working
        # directory is not the project's.
        config.set_main_option("script_location", str(self._root / "migrations"))
        config.set_main_option("path_separator", "os")
        config.set_main_option("prepend_sys_path", str(self._root))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    async def upgrade_to_latest(self) -> None:
        async with self._engine.begin() as connection:
            await connection.run_sync(self._upgrade)
