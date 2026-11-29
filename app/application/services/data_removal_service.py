"""Remove my data: delete every message sent from an email address, right away.

Implements RemoveFeedbackByEmailPort. The request is not kept anywhere (storing the address would
defeat the purpose) and the answer is the same whether or not anything matched.
"""

from __future__ import annotations

from datetime import timedelta

from app.application.ports.clock import Clock
from app.application.ports.feedback_purger import FeedbackPurger
from app.application.ports.feedback_writer import FeedbackWriter
from app.domain.errors import InvalidFeedbackError, TooManyMessagesError
from app.domain.feedback import DataRemovalRequest

CAP_WINDOW = timedelta(hours=1)


class RemoveFeedbackByEmail:
    def __init__(
        self,
        purger: FeedbackPurger,
        writer: FeedbackWriter,
        clock: Clock,
        *,
        hourly_limit: int,
    ) -> None:
        self._purger = purger
        self._writer = writer
        self._clock = clock
        self._hourly_limit = hourly_limit

    async def remove(self, request: DataRemovalRequest, *, trap_filled: bool) -> None:
        if trap_filled:
            # A bot filled the hidden field: answer as if it worked and delete nothing.
            return
        # The service's own hourly cap, the same count the receive path uses; a removal request
        # leaves nothing behind to count, so it cannot be counted itself.
        if await self._writer.count_since(self._clock.now() - CAP_WINDOW) >= self._hourly_limit:
            raise TooManyMessagesError(
                "Too many messages have been sent in the last hour. Please try again later."
            )
        problems = request.problems()
        if problems:
            raise InvalidFeedbackError(problems)
        await self._purger.delete_by_email(request.email)
