"""Purging, removing and reading in Postgres, each in its own schema so that real rows in the
dev database are never touched (skipped when no database is reachable)."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

import app.worker as worker
from app.adapters.outbound.clock import SystemClock
from app.adapters.outbound.db import (
    BugReportRow,
    ContentRequestRow,
    GeneralMessageRow,
    ImprovementRequestRow,
    SqlFeedbackStore,
    create_engine,
    create_session_factory,
)
from app.adapters.outbound.id_generator import UuidGenerator
from app.domain.errors import StoreUnavailableError
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    Feedback,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)
from app.settings import Settings
from app.wiring import Wiring

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=365)

type Row = BugReportRow | ImprovementRequestRow | ContentRequestRow | GeneralMessageRow

KINDS: list[tuple[type[Row], Feedback]] = [
    (BugReportRow, BugReport(message="Wrong", page_address="/ontario/", email="a@b.ca")),
    (ImprovementRequestRow, ImprovementRequest(message="More", benefit="Faster", email="a@b.ca")),
    (
        ContentRequestRow,
        ContentRequest(
            message="May we?", email="a@b.ca", organisation="A Club", where_it_appears="News"
        ),
    ),
    (GeneralMessageRow, GeneralMessage(message="Hello", email="a@b.ca")),
]


@pytest.fixture
def store(isolated: AsyncEngine) -> SqlFeedbackStore:
    return SqlFeedbackStore(create_session_factory(isolated))


def received(feedback: Feedback, at: datetime = NOW, id_: UUID | None = None) -> ReceivedFeedback:
    return ReceivedFeedback(id=id_ or uuid4(), received_at=at, feedback=feedback)


async def ids_in(engine: AsyncEngine, table: type[Row]) -> set[UUID]:
    async with create_session_factory(engine)() as session:
        return set(await session.scalars(select(table.id)))


@pytest.mark.parametrize(("table", "feedback"), KINDS, ids=lambda value: type(value).__name__)
async def test_purge_deletes_what_is_older_than_the_cutoff_from_each_table(
    store: SqlFeedbackStore, isolated: AsyncEngine, table: type[Row], feedback: Feedback
) -> None:
    old = received(feedback, CUTOFF - timedelta(seconds=1))
    on_the_cutoff = received(feedback, CUTOFF)
    recent = received(feedback, NOW)
    for item in (old, on_the_cutoff, recent):
        await store.save(item)

    await store.delete_older_than(CUTOFF)

    assert await ids_in(isolated, table) == {on_the_cutoff.id, recent.id}


async def test_purge_clears_all_four_tables_in_one_call(
    store: SqlFeedbackStore, isolated: AsyncEngine
) -> None:
    for _, feedback in KINDS:
        await store.save(received(feedback, CUTOFF - timedelta(days=30)))
        await store.save(received(feedback, NOW))

    await store.delete_older_than(CUTOFF)

    for table, _ in KINDS:
        assert len(await ids_in(isolated, table)) == 1


async def test_removal_deletes_every_message_with_the_address_from_all_four_tables(
    store: SqlFeedbackStore, isolated: AsyncEngine
) -> None:
    for _, feedback in KINDS:
        await store.save(received(feedback))
    keep = [
        received(GeneralMessage(message="other", email="other@b.ca")),
        received(GeneralMessage(message="longer", email="aa@b.ca")),
        received(GeneralMessage(message="suffix", email="a@b.ca.au")),
        received(GeneralMessage(message="no email")),
    ]
    for item in keep:
        await store.save(item)

    await store.delete_by_email("a@b.ca")

    for table, _ in KINDS[:3]:
        assert await ids_in(isolated, table) == set()
    assert await ids_in(isolated, GeneralMessageRow) == {item.id for item in keep}


async def test_removal_by_an_address_made_of_sql_deletes_only_that_address(
    store: SqlFeedbackStore, isolated: AsyncEngine
) -> None:
    attack = "x'; DELETE FROM general_messages; --@b.ca"
    other = received(GeneralMessage(message="stays", email="o@b.ca"))
    await store.save(other)

    await store.delete_by_email(attack)

    assert await ids_in(isolated, GeneralMessageRow) == {other.id}


async def test_list_unreviewed_returns_domain_objects_of_every_kind_oldest_first(
    store: SqlFeedbackStore,
) -> None:
    items = [
        received(feedback, NOW + timedelta(minutes=minute))
        for minute, (_, feedback) in enumerate(reversed(KINDS))
    ]
    for item in reversed(items):
        await store.save(item)

    assert await store.list_unreviewed() == items
    assert [type(item.feedback) for item in items] == [
        GeneralMessage,
        ContentRequest,
        ImprovementRequest,
        BugReport,
    ]


async def test_mark_reviewed_takes_a_message_off_the_list(store: SqlFeedbackStore) -> None:
    first = received(KINDS[0][1], NOW)
    second = received(KINDS[2][1], NOW + timedelta(minutes=1))
    await store.save(first)
    await store.save(second)

    assert await store.mark_reviewed(second.id) is True

    assert await store.list_unreviewed() == [first]
    assert await store.mark_reviewed(uuid4()) is False


async def test_a_database_that_cannot_be_reached_raises_the_store_error() -> None:
    engine = create_engine(Settings(database_url="postgresql+asyncpg://app:app@127.0.0.1:1/app"))
    store = SqlFeedbackStore(create_session_factory(engine))
    try:
        with pytest.raises(StoreUnavailableError):
            await store.delete_older_than(NOW)
        with pytest.raises(StoreUnavailableError):
            await store.delete_by_email("a@b.ca")
        with pytest.raises(StoreUnavailableError):
            await store.list_unreviewed()
        with pytest.raises(StoreUnavailableError):
            await store.mark_reviewed(uuid4())
    finally:
        await engine.dispose()


def test_the_review_commands_work_end_to_end(
    isolated: AsyncEngine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Through the worker, in the test's own schema. The worker runs its own event loop, so it
    builds its engine inside that loop, as it does in production."""
    schema = isolated.get_execution_options()["schema_translate_map"][None]
    item = received(GeneralMessage(message="Please add Yukon", email="a@b.ca"))

    def build_wiring(settings: Settings) -> Wiring:
        engine = create_engine(settings).execution_options(schema_translate_map={None: schema})
        factory = create_session_factory(engine)
        return Wiring(
            engine=engine,
            session_factory=factory,
            clock=SystemClock(),
            ids=UuidGenerator(),
            feedback=SqlFeedbackStore(factory),
        )

    async def save() -> None:
        wiring = build_wiring(Settings())
        try:
            await wiring.feedback.save(item)
        finally:
            await wiring.dispose()

    asyncio.run(save())
    monkeypatch.setattr(worker, "build_wiring", build_wiring)

    assert worker.list_feedback() == 0
    assert str(item.id) in capsys.readouterr().out
    assert worker.mark_reviewed(str(item.id)) == 0
    capsys.readouterr()
    assert worker.list_feedback() == 0
    assert str(item.id) not in capsys.readouterr().out
    assert worker.mark_reviewed(str(uuid4())) == 1
