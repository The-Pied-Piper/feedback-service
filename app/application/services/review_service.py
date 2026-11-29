"""Reading messages: what we have not read yet, and marking one read.

`ListUnreviewed` implements ListUnreviewedPort and `MarkReviewed` implements MarkReviewedPort.
Both hand back domain objects; showing them is the command line's job.
"""

from __future__ import annotations

from uuid import UUID

from app.application.ports.feedback_reader import FeedbackReader
from app.domain.feedback import ReceivedFeedback


class ListUnreviewed:
    def __init__(self, reader: FeedbackReader) -> None:
        self._reader = reader

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        return await self._reader.list_unreviewed()


class MarkReviewed:
    def __init__(self, reader: FeedbackReader) -> None:
        self._reader = reader

    async def mark_reviewed(self, id: UUID) -> bool:
        return await self._reader.mark_reviewed(id)
