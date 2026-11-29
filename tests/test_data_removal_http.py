"""POST /data-removal-requests through the real spec and handlers, with a fake purger; then once
against the real database, to see that asking leaves nothing behind."""

import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.testclient import TestClient

import app.main as main
from app.adapters.inbound.data_removal_adapter import DataRemovalRequestAdapter
from app.adapters.inbound.feedback_adapter import FeedbackRequestAdapter
from app.adapters.inbound.status_adapter import StatusRequestAdapter
from app.adapters.outbound.clock import SystemClock
from app.adapters.outbound.db import Base, SqlFeedbackStore, create_session_factory
from app.adapters.outbound.id_generator import UuidGenerator
from app.application.services.data_removal_service import RemoveFeedbackByEmail
from app.application.services.feedback_service import ReceiveFeedback
from app.application.services.status_service import StatusService
from app.domain.errors import StoreUnavailableError
from app.domain.feedback import DataRemovalRequest, GeneralMessage, ReceivedFeedback
from app.generated.handlers import Adapters
from app.settings import Settings
from app.wiring import Wiring

BASE = "/feedback/api/v1"
LIMIT = 3
SECRET_EMAIL = "private.person@example.ca"


class MemoryStore:
    """Both ports the removal use case asks for, in memory."""

    def __init__(self) -> None:
        self.saved: list[ReceivedFeedback] = []
        self.deleted_for: list[str] = []
        self.fail_with: Exception | None = None

    async def save(self, received: ReceivedFeedback) -> None:
        self.saved.append(received)

    async def count_since(self, since: datetime) -> int:
        return sum(1 for received in self.saved if received.received_at >= since)

    async def delete_older_than(self, cutoff: datetime) -> None:
        raise AssertionError("not used by this endpoint")

    async def delete_by_email(self, email: str) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.deleted_for.append(email)


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def client(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    def build_adapters(settings: Settings, wiring: Wiring) -> Adapters:
        receive = ReceiveFeedback(store, wiring.ids, wiring.clock, hourly_limit=LIMIT)
        remove = RemoveFeedbackByEmail(store, store, wiring.clock, hourly_limit=LIMIT)
        return Adapters(
            data_removal=DataRemovalRequestAdapter(remove),
            feedback=FeedbackRequestAdapter(receive),
            status=StatusRequestAdapter(StatusService([])),
        )

    monkeypatch.setattr(main, "build_adapters", build_adapters)
    with main.create_app(Settings()).test_client() as test_client:
        yield test_client


def remove(client: TestClient, body: dict[str, Any]) -> Any:
    return client.post(f"{BASE}/data-removal-requests", json=body)


def test_it_answers_200_done_and_deletes_by_the_lowercase_address(
    client: TestClient, store: MemoryStore
) -> None:
    response = remove(client, {"email": "Private.Person@Example.CA"})

    assert response.status_code == 200
    assert response.json() == {"status": "done"}
    assert store.deleted_for == [SECRET_EMAIL]


def test_the_answer_is_the_same_whether_or_not_anything_matched(client: TestClient) -> None:
    first = remove(client, {"email": "someone@example.ca"})
    second = remove(client, {"email": "nobody.has.written@example.ca"})

    assert (first.status_code, first.content) == (second.status_code, second.content)


def test_a_filled_trap_looks_like_success_and_deletes_nothing(
    client: TestClient, store: MemoryStore
) -> None:
    response = remove(client, {"email": SECRET_EMAIL, "website": "http://spam.example"})

    assert response.status_code == 200
    assert response.json() == {"status": "done"}
    assert store.deleted_for == []


def test_the_hourly_cap_answers_429(client: TestClient, store: MemoryStore) -> None:
    for number in range(LIMIT):
        post = client.post(f"{BASE}/general-messages", json={"message": f"Message {number}"})
        assert post.status_code == 201

    response = remove(client, {"email": SECRET_EMAIL})

    assert response.status_code == 429
    assert store.deleted_for == []


def test_something_that_is_not_an_address_is_a_422_naming_email(
    client: TestClient, store: MemoryStore
) -> None:
    response = remove(client, {"email": "not an address"})

    assert response.status_code == 422
    fields = [v["field"] for d in response.json()["error"]["details"] for v in d["fieldViolations"]]
    assert fields == ["email"]
    assert "not an address" not in response.text
    assert store.deleted_for == []


@pytest.mark.parametrize("body", [{}, {"email": SECRET_EMAIL, "extra": 1}, {"email": "x" * 255}])
def test_a_body_that_does_not_match_the_spec_is_a_400(
    client: TestClient, store: MemoryStore, body: dict[str, Any]
) -> None:
    response = remove(client, body)

    assert response.status_code == 400
    assert store.deleted_for == []


def test_a_store_that_cannot_delete_is_a_503_never_done(
    client: TestClient, store: MemoryStore
) -> None:
    store.fail_with = StoreUnavailableError("The messages could not be deleted.")

    response = remove(client, {"email": SECRET_EMAIL})

    assert response.status_code == 503
    assert "done" not in response.text
    assert SECRET_EMAIL not in response.text


def test_the_address_is_never_logged_on_any_path(
    client: TestClient, store: MemoryStore, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("DEBUG"):
        remove(client, {"email": SECRET_EMAIL})
        remove(client, {"email": SECRET_EMAIL, "website": "x"})
        remove(client, {"email": SECRET_EMAIL, "extra": SECRET_EMAIL})
        remove(client, {"email": SECRET_EMAIL + "x" * 300})
        store.fail_with = RuntimeError(SECRET_EMAIL)
        remove(client, {"email": SECRET_EMAIL})
        store.fail_with = StoreUnavailableError("The messages could not be deleted.")
        remove(client, {"email": SECRET_EMAIL})

    logged = json.dumps([record.getMessage() for record in caplog.records])
    assert "private.person" not in logged
    assert "example.ca" not in logged


@pytest.fixture
async def real_wiring(isolated: AsyncEngine) -> AsyncIterator[Wiring]:
    factory = create_session_factory(isolated)
    yield Wiring(
        engine=isolated,
        session_factory=factory,
        clock=SystemClock(),
        ids=UuidGenerator(),
        feedback=SqlFeedbackStore(factory),
    )


async def text_columns_holding(wiring: Wiring, needle: str) -> int:
    """How many rows, in any table, hold the needle in any text column."""
    found = 0
    async with wiring.session_factory() as session:
        for table in Base.metadata.sorted_tables:
            for column in table.columns:
                if isinstance(column.type, Text | String):
                    found += (
                        await session.scalar(
                            select(func.count()).select_from(table).where(column.contains(needle))
                        )
                        or 0
                    )
    return found


async def test_asking_leaves_nothing_in_the_database(real_wiring: Wiring) -> None:
    email = f"removal-{uuid4().hex}@example.ca"
    received = ReceivedFeedback(
        id=uuid4(),
        received_at=datetime.now(UTC),
        feedback=GeneralMessage(message="Hi", email=email),
    )
    await real_wiring.feedback.save(received)
    assert await text_columns_holding(real_wiring, email) == 1
    remove_it = RemoveFeedbackByEmail(
        real_wiring.feedback,
        real_wiring.feedback,
        real_wiring.clock,
        hourly_limit=10**6,
    )
    await remove_it.remove(DataRemovalRequest(email=email.upper()), trap_filled=False)
    await remove_it.remove(DataRemovalRequest(email=email), trap_filled=False)

    assert await text_columns_holding(real_wiring, email) == 0
    assert set(Base.metadata.tables) == {
        "job_runs",
        "bug_reports",
        "improvement_requests",
        "content_requests",
        "general_messages",
    }
