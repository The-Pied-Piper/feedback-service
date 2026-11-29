"""What the application needs from storage to delete messages."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class FeedbackPurger(Protocol):
    async def delete_older_than(self, cutoff: datetime) -> None:
        """Delete every message of every kind that arrived before `cutoff`."""
        ...

    async def delete_by_email(self, email: str) -> None:
        """Delete every message of every kind sent from `email` (lowercase), and nothing else."""
        ...
