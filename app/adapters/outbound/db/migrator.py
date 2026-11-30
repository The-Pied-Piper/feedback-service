"""Runs the Alembic migrations (`alembic upgrade head`) from inside the service.

The same migrations and the same `migrations/env.py` the command line uses, so the database is
changed one way only. Alembic's environment starts its own event loop, so the upgrade runs on a
worker thread and the caller's loop stays free.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

# app/adapters/outbound/db/migrator.py -> the directory that holds alembic.ini and migrations/.
_ROOT = Path(__file__).resolve().parents[4]


class AlembicMigrator:
    def __init__(self, root: Path = _ROOT) -> None:
        self._root = root

    def _config(self) -> Config:
        config = Config(str(self._root / "alembic.ini"))
        # alembic.ini names these relative to the working directory; a function's working
        # directory is not the project's.
        config.set_main_option("script_location", str(self._root / "migrations"))
        config.set_main_option("path_separator", "os")
        config.set_main_option("prepend_sys_path", str(self._root))
        return config

    async def upgrade_to_latest(self) -> None:
        await asyncio.to_thread(command.upgrade, self._config(), "head")
