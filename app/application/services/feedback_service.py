"""Receiving feedback: the same steps for every kind, never looking at which kind it is.

Implements ReceiveFeedbackPort. `service-gen sync` creates this file for the ``Feedback`` tag
and never overwrites it.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from app.application.ports.clock import Clock
from app.application.ports.feedback_writer import FeedbackWriter
from app.application.ports.id_generator import IdGenerator
from app.domain.errors import InvalidFeedbackError, TooManyMessagesError
from app.domain.feedback import Feedback, ReceivedFeedback

CAP_WINDOW = timedelta(hours=1)


class ReceiveFeedback:
    def __init__(
        self, writer: FeedbackWriter, ids: IdGenerator, clock: Clock, *, hourly_limit: int
    ) -> None:
        self._writer = writer
        self._ids = ids
        self._clock = clock
        self._hourly_limit = hourly_limit

    async def receive(self, feedback: Feedback, *, trap_filled: bool) -> UUID:
        if trap_filled:
            # A bot filled the hidden field: answer as if it worked and keep nothing.
            return self._ids.new_id()
        now = self._clock.now()
        # A soft cap: the count and the save are separate steps, so a burst of simultaneous
        # requests can overshoot it. It bounds the rate; it is not an exact limit.
        if await self._writer.count_since(now - CAP_WINDOW) >= self._hourly_limit:
            raise TooManyMessagesError(
                "Too many messages have been sent in the last hour. Please try again later."
            )
        problems = feedback.problems()
        if problems:
            raise InvalidFeedbackError(problems)
        received = ReceivedFeedback(id=self._ids.new_id(), received_at=now, feedback=feedback)
        await self._writer.save(received)
        return received.id
