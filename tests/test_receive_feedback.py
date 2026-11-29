"""ReceiveFeedback with in-memory fakes: the same steps for every kind."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.application.services.feedback_service import ReceiveFeedback
from app.domain.errors import InvalidFeedbackError, TooManyMessagesError
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    Feedback,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class FakeClock:
    def now(self) -> datetime:
        return NOW


class FakeIds:
    def __init__(self) -> None:
        self.issued = 0

    def new_id(self) -> UUID:
        self.issued += 1
        return UUID(int=self.issued)


class FakeWriter:
    def __init__(self, recent: int = 0) -> None:
        self.saved: list[ReceivedFeedback] = []
        self.recent = recent
        self.asked_since: list[datetime] = []

    async def save(self, received: ReceivedFeedback) -> None:
        self.saved.append(received)

    async def count_since(self, since: datetime) -> int:
        self.asked_since.append(since)
        return self.recent + len(self.saved)


def service(writer: FakeWriter, ids: FakeIds | None = None, limit: int = 30) -> ReceiveFeedback:
    return ReceiveFeedback(writer, ids or FakeIds(), FakeClock(), hourly_limit=limit)


ALL_KINDS: list[Feedback] = [
    BugReport(message="The rate looks wrong"),
    ImprovementRequest(message="Please add Yukon"),
    ContentRequest(message="May we quote you?", email="a@b.ca"),
    GeneralMessage(message="Hello there"),
]


@pytest.mark.parametrize("feedback", ALL_KINDS, ids=lambda f: type(f).__name__)
async def test_every_kind_is_stamped_saved_and_answered_with_its_id(feedback: Feedback) -> None:
    writer = FakeWriter()

    received_id = await service(writer).receive(feedback, trap_filled=False)

    assert received_id == UUID(int=1)
    assert writer.saved == [ReceivedFeedback(id=UUID(int=1), received_at=NOW, feedback=feedback)]


async def test_the_cap_is_asked_for_the_last_hour() -> None:
    writer = FakeWriter()

    await service(writer).receive(ALL_KINDS[0], trap_filled=False)

    assert writer.asked_since == [NOW - timedelta(hours=1)]


async def test_a_message_below_the_cap_is_kept_and_one_at_the_cap_is_refused() -> None:
    below = FakeWriter(recent=29)
    await service(below).receive(ALL_KINDS[3], trap_filled=False)
    assert len(below.saved) == 1

    full = FakeWriter(recent=30)
    with pytest.raises(TooManyMessagesError):
        await service(full).receive(ALL_KINDS[3], trap_filled=False)
    assert full.saved == []


async def test_the_limit_comes_from_the_root() -> None:
    writer = FakeWriter(recent=2)
    with pytest.raises(TooManyMessagesError):
        await service(writer, limit=2).receive(ALL_KINDS[3], trap_filled=False)


async def test_a_message_with_problems_is_refused_and_not_kept() -> None:
    writer = FakeWriter()

    with pytest.raises(InvalidFeedbackError) as caught:
        await service(writer).receive(ContentRequest(message="Hi", email=None), trap_filled=False)

    assert [problem.field for problem in caught.value.problems] == ["email"]
    assert writer.saved == []


async def test_a_filled_trap_gets_a_fake_id_and_nothing_is_kept_or_asked() -> None:
    writer = FakeWriter(recent=1000)
    ids = FakeIds()

    # Even a message that would be refused for the cap and for its content: the bot is told
    # nothing and sees a success.
    fake_id = await service(writer, ids).receive(
        ContentRequest(message="", email=None), trap_filled=True
    )

    assert fake_id == UUID(int=1)
    assert ids.issued == 1
    assert writer.saved == []
    assert writer.asked_since == []


async def test_the_cap_is_checked_before_the_message_is_judged() -> None:
    writer = FakeWriter(recent=30)
    with pytest.raises(TooManyMessagesError):
        await service(writer).receive(GeneralMessage(message=""), trap_filled=False)
