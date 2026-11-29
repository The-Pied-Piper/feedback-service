"""The driving port of Remove my data: what the inbound adapters call."""

from __future__ import annotations

from typing import Protocol

from app.domain.feedback import DataRemovalRequest


class RemoveFeedbackByEmailPort(Protocol):
    async def remove(self, request: DataRemovalRequest, *, trap_filled: bool) -> None:
        """Delete every message sent from the address, right away, and keep no record of asking.

        Returns the same way whether or not anything matched. Raises `InvalidFeedbackError` for
        something that is not an email address and `TooManyMessagesError` when the hourly cap is
        reached. A filled trap field deletes nothing and returns as usual.
        """
        ...
