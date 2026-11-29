"""The driving ports of reading messages: what the command line calls."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.domain.feedback import ReceivedFeedback


class ListUnreviewedPort(Protocol):
    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        """Every message not yet marked reviewed, oldest first; its class is its kind."""
        ...


class MarkReviewedPort(Protocol):
    async def mark_reviewed(self, id: UUID) -> bool:
        """Mark one message reviewed once we have written the issue from it. False if unknown."""
        ...
