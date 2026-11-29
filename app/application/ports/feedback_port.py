"""The driving port of the receive path: what the inbound adapters call.

`service-gen sync` creates this file for the ``Feedback`` tag and never overwrites it.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.domain.feedback import Feedback


class ReceiveFeedbackPort(Protocol):
    async def receive(self, feedback: Feedback, *, trap_filled: bool) -> UUID:
        """Take one message of any kind and return its id.

        Raises `InvalidFeedbackError` for a message that breaks a rule and
        `TooManyMessagesError` when the hourly cap is reached. A filled trap field gets an id
        like any other, and nothing is kept.
        """
        ...
