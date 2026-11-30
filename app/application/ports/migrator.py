"""The "bring the database schema up to date" port, called by the inbound adapters that trigger
it."""

from __future__ import annotations

from typing import Protocol


class Migrator(Protocol):
    async def upgrade_to_latest(self) -> None:
        """Apply every migration not yet applied. Returns when the schema is current; raises when
        a migration fails."""
        ...
