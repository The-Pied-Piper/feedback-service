"""What the application needs from storage to read messages for review."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.domain.feedback import ReceivedFeedback


class FeedbackReader(Protocol):
    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        """Every message of every kind that has not been marked reviewed, oldest first."""
        ...

    async def mark_reviewed(self, id: UUID) -> bool:
        """Mark one message reviewed. False when no message has that id."""
        ...
