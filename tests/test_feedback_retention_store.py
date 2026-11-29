"""Purging, removing and reading in Postgres, each in its own schema so that real rows in the
dev database are never touched (skipped when no database is reachable)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

import app.worker as worker
from app.adapters.outbound.db import (
    Base,
    BugReportRow,
    ContentRequestRow,
    GeneralMessageRow,
    ImprovementRequestRow,
    SqlFeedbackStore,
    create_engine,
    create_session_factory,
)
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
async def isolated() -> AsyncIterator[AsyncEngine]:
    """The four tables in a schema made for this test and dropped after it."""
    schema = f"test_{uuid4().hex}"
    base = create_engine(Settings())
    try:
        async with base.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    except OSError:
        await base.dispose()
        pytest.skip("no database reachable")
    engine = base.execution_options(schema_translate_map={None: schema})
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    async with base.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await base.dispose()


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


def test_the_review_commands_work_end_to_end(capsys: pytest.CaptureFixture[str]) -> None:
    """Through the worker against the dev database; the one message it adds is its own and goes."""
    email = f"e2e-{uuid4().hex}@example.ca"
    item = received(GeneralMessage(message="Please add Yukon", email=email))

    async def with_store(action: Callable[[SqlFeedbackStore], Awaitable[object]]) -> None:
        engine = create_engine(Settings())
        try:
            await action(SqlFeedbackStore(create_session_factory(engine)))
        finally:
            await engine.dispose()

    try:
        asyncio.run(with_store(lambda store: store.save(item)))
    except OSError:
        pytest.skip("no database reachable")
    try:
        assert worker.list_feedback() == 0
        assert str(item.id) in capsys.readouterr().out
        assert worker.mark_reviewed(str(item.id)) == 0
        capsys.readouterr()
        assert worker.list_feedback() == 0
        assert str(item.id) not in capsys.readouterr().out
        assert worker.mark_reviewed(str(uuid4())) == 1
    finally:
        asyncio.run(with_store(lambda store: store.delete_by_email(email)))
