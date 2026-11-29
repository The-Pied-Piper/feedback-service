"""PurgeOldFeedback, RemoveFeedbackByEmail and the review services, with in-memory fakes."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.application.services.data_removal_service import RemoveFeedbackByEmail
from app.application.services.purge_service import RETENTION, PurgeOldFeedback
from app.application.services.review_service import ListUnreviewed, MarkReviewed
from app.domain.errors import InvalidFeedbackError, TooManyMessagesError
from app.domain.feedback import DataRemovalRequest, GeneralMessage, ReceivedFeedback

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class FakeClock:
    def now(self) -> datetime:
        return NOW


class FakePurger:
    def __init__(self) -> None:
        self.cutoffs: list[datetime] = []
        self.emails: list[str] = []

    async def delete_older_than(self, cutoff: datetime) -> None:
        self.cutoffs.append(cutoff)

    async def delete_by_email(self, email: str) -> None:
        self.emails.append(email)


class FakeWriter:
    def __init__(self, recent: int = 0) -> None:
        self.recent = recent
        self.asked_since: list[datetime] = []

    async def save(self, received: ReceivedFeedback) -> None:
        raise AssertionError("a removal request is never saved")

    async def count_since(self, since: datetime) -> int:
        self.asked_since.append(since)
        return self.recent


class FakeReader:
    def __init__(self, messages: list[ReceivedFeedback]) -> None:
        self.messages = messages
        self.marked: list[UUID] = []

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        return self.messages

    async def mark_reviewed(self, id: UUID) -> bool:
        self.marked.append(id)
        return any(m.id == id for m in self.messages)


def remover(
    purger: FakePurger, writer: FakeWriter | None = None, limit: int = 30
) -> RemoveFeedbackByEmail:
    return RemoveFeedbackByEmail(purger, writer or FakeWriter(), FakeClock(), hourly_limit=limit)


async def test_the_purge_deletes_what_is_older_than_the_retention_period() -> None:
    purger = FakePurger()

    await PurgeOldFeedback(purger, FakeClock()).run()

    assert purger.cutoffs == [NOW - RETENTION]
    assert timedelta(days=365) <= RETENTION <= timedelta(days=366)


async def test_removal_deletes_by_the_lowercase_address() -> None:
    purger = FakePurger()

    await remover(purger).remove(
        DataRemovalRequest(email="Sam.Smith@Example.CA"), trap_filled=False
    )

    assert purger.emails == ["sam.smith@example.ca"]


async def test_removal_answers_the_same_whether_or_not_anything_matched() -> None:
    class Empty(FakePurger):
        async def delete_by_email(self, email: str) -> None:
            return None

    # Nothing comes back to tell the caller which it was: both just return.
    for purger in (FakePurger(), Empty()):
        await remover(purger).remove(DataRemovalRequest(email="a@b.ca"), trap_filled=False)


async def test_a_filled_trap_deletes_nothing_and_answers_as_usual() -> None:
    purger = FakePurger()
    writer = FakeWriter()

    await remover(purger, writer).remove(DataRemovalRequest(email="a@b.ca"), trap_filled=True)

    assert purger.emails == []
    assert writer.asked_since == []


async def test_something_that_is_not_an_address_is_refused_and_deletes_nothing() -> None:
    purger = FakePurger()

    with pytest.raises(InvalidFeedbackError) as caught:
        await remover(purger).remove(DataRemovalRequest(email="nope"), trap_filled=False)

    assert [problem.field for problem in caught.value.problems] == ["email"]
    assert purger.emails == []


async def test_the_hourly_cap_applies_to_removal_too() -> None:
    purger = FakePurger()
    writer = FakeWriter(recent=3)

    with pytest.raises(TooManyMessagesError):
        await remover(purger, writer, limit=3).remove(
            DataRemovalRequest(email="a@b.ca"), trap_filled=False
        )

    assert writer.asked_since == [NOW - timedelta(hours=1)]
    assert purger.emails == []


async def test_review_services_pass_through_to_the_reader() -> None:
    message = ReceivedFeedback(
        id=UUID(int=1), received_at=NOW, feedback=GeneralMessage(message="Hello")
    )
    reader = FakeReader([message])

    assert await ListUnreviewed(reader).list_unreviewed() == [message]
    assert await MarkReviewed(reader).mark_reviewed(UUID(int=1)) is True
    assert await MarkReviewed(reader).mark_reviewed(UUID(int=2)) is False
