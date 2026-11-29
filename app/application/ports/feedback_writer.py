"""What the application needs from storage to keep messages."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from app.domain.feedback import ReceivedFeedback


class FeedbackWriter(Protocol):
    async def save(self, received: ReceivedFeedback) -> None:
        """Keep one message."""
        ...

    async def count_since(self, since: datetime) -> int:
        """How many messages, of every kind, arrived at or after `since`."""
        ...
