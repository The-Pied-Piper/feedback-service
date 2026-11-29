"""The Postgres writer, against the dev database (skipped when none is reachable)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.outbound.db import (
    Base,
    BugReportRow,
    ContentRequestRow,
    GeneralMessageRow,
    ImprovementRequestRow,
    SqlFeedbackWriter,
    create_engine,
    create_session_factory,
)
from app.domain.errors import StoreUnavailableError
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)
from app.settings import Settings

type Row = BugReportRow | ImprovementRequestRow | ContentRequestRow | GeneralMessageRow
TABLES: list[type[Row]] = [
    BugReportRow,
    ImprovementRequestRow,
    ContentRequestRow,
    GeneralMessageRow,
]


@pytest.fixture
def base_time() -> datetime:
    """A moment far from any real row and from other runs, so counts see only what a test saved."""
    return datetime(2099, 1, 1, tzinfo=UTC) + timedelta(minutes=uuid4().int % 50_000_000)


@pytest.fixture
async def engine(base_time: datetime) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(Settings())
    created: list[type[Row]] = []
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT 1"))
            # The tables come from the migrations. Create a missing one here, and drop it
            # afterwards only if this fixture made it and nobody else has rows in it.
            existing = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
            created = [t for t in TABLES if t.__tablename__ not in existing]
            tables = [Base.metadata.tables[t.__tablename__] for t in created]
            await connection.run_sync(lambda c: Base.metadata.create_all(c, tables))
    except OSError:
        await engine.dispose()
        pytest.skip("no database reachable")
    yield engine
    async with engine.begin() as connection:
        for table in TABLES:
            await connection.execute(
                delete(table).where(
                    table.created_at >= base_time - timedelta(hours=3),
                    table.created_at <= base_time + timedelta(hours=3),
                )
            )
        for table in created:
            remaining = await connection.scalar(select(func.count()).select_from(table))
            if remaining == 0:
                await connection.run_sync(Base.metadata.tables[table.__tablename__].drop)
    await engine.dispose()


@pytest.fixture
def writer(engine: AsyncEngine) -> SqlFeedbackWriter:
    return SqlFeedbackWriter(create_session_factory(engine))


def received(
    base_time: datetime,
    feedback: BugReport | ImprovementRequest | ContentRequest | GeneralMessage,
    minutes: int = 0,
) -> ReceivedFeedback:
    return ReceivedFeedback(
        id=uuid4(), received_at=base_time + timedelta(minutes=minutes), feedback=feedback
    )


async def rows[T: Row](engine: AsyncEngine, table: type[T], id_: UUID) -> list[T]:
    async with create_session_factory(engine)() as session:
        result = await session.execute(select(table).where(table.id == id_))
        return list(result.scalars().all())


async def test_each_kind_goes_to_its_own_table_with_its_own_columns(
    writer: SqlFeedbackWriter, engine: AsyncEngine, base_time: datetime
) -> None:
    bug = received(base_time, BugReport(message="Wrong", page_address="/ontario/", email="a@b.ca"))
    improvement = received(base_time, ImprovementRequest(message="More", benefit="Faster"))
    content = received(
        base_time,
        ContentRequest(
            message="May we?", email="c@d.ca", organisation="A Club", where_it_appears="Newsletter"
        ),
    )
    general = received(base_time, GeneralMessage(message="Hello"))
    for item in (bug, improvement, content, general):
        await writer.save(item)

    [bug_row] = await rows(engine, BugReportRow, bug.id)
    assert (bug_row.message, bug_row.page_address, bug_row.email) == (
        "Wrong",
        "/ontario/",
        "a@b.ca",
    )
    assert bug_row.created_at == bug.received_at
    assert bug_row.reviewed is False
    [improvement_row] = await rows(engine, ImprovementRequestRow, improvement.id)
    assert (improvement_row.message, improvement_row.benefit) == ("More", "Faster")
    [content_row] = await rows(engine, ContentRequestRow, content.id)
    assert (content_row.organisation, content_row.where_it_appears, content_row.email) == (
        "A Club",
        "Newsletter",
        "c@d.ca",
    )
    [general_row] = await rows(engine, GeneralMessageRow, general.id)
    assert (general_row.message, general_row.email) == ("Hello", None)
    # Nothing leaks into another kind's table.
    assert await rows(engine, GeneralMessageRow, bug.id) == []
    assert await rows(engine, BugReportRow, general.id) == []


async def test_count_since_counts_every_kind_from_the_moment_given(
    writer: SqlFeedbackWriter, base_time: datetime
) -> None:
    await writer.save(received(base_time, BugReport(message="Old"), minutes=-90))
    await writer.save(received(base_time, BugReport(message="In"), minutes=-30))
    await writer.save(received(base_time, ImprovementRequest(message="In"), minutes=-20))
    await writer.save(
        received(base_time, ContentRequest(message="In", email="a@b.ca"), minutes=-10)
    )
    await writer.save(received(base_time, GeneralMessage(message="In"), minutes=0))

    assert await writer.count_since(base_time - timedelta(hours=1)) == 4
    assert await writer.count_since(base_time) == 1
    assert await writer.count_since(base_time + timedelta(minutes=1)) == 0


async def test_a_message_made_of_sql_is_stored_and_read_back_unchanged(
    writer: SqlFeedbackWriter, engine: AsyncEngine, base_time: datetime
) -> None:
    attack = "'; DROP TABLE general_messages; --\" OR 1=1; SELECT pg_sleep(1) /* \\ $1 %s :id */"
    item = received(base_time, GeneralMessage(message=attack, email="x'y@z.ca"))

    await writer.save(item)

    [row] = await rows(engine, GeneralMessageRow, item.id)
    assert row.message == attack
    assert row.email == "x'y@z.ca"
    assert await writer.count_since(base_time) == 1


async def test_email_is_indexed_in_every_table(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        indexed = await connection.run_sync(
            lambda sync: {
                table.__tablename__: {
                    tuple(index["column_names"])
                    for index in inspect(sync).get_indexes(table.__tablename__)
                }
                for table in TABLES
            }
        )
    for table in TABLES:
        assert ("email",) in indexed[table.__tablename__]
        assert ("created_at",) in indexed[table.__tablename__]


async def test_a_failed_save_raises_an_error_without_the_message_or_the_email(
    writer: SqlFeedbackWriter, base_time: datetime, caplog: pytest.LogCaptureFixture
) -> None:
    first = received(base_time, GeneralMessage(message="first", email="a@b.ca"))
    await writer.save(first)
    secret = "my-secret-sentence-about-my-salary"
    duplicate = ReceivedFeedback(
        id=first.id,
        received_at=first.received_at,
        feedback=GeneralMessage(message=secret, email="private@example.ca"),
    )

    with caplog.at_level("DEBUG"), pytest.raises(StoreUnavailableError) as caught:
        await writer.save(duplicate)

    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    for shown in (str(caught.value), repr(caught.value), caplog.text):
        assert secret not in shown
        assert "private@example.ca" not in shown


async def test_a_database_that_cannot_be_reached_raises_the_store_error() -> None:
    engine = create_engine(Settings(database_url="postgresql+asyncpg://app:app@127.0.0.1:1/app"))
    writer = SqlFeedbackWriter(create_session_factory(engine))
    try:
        with pytest.raises(StoreUnavailableError):
            await writer.count_since(datetime(2099, 1, 1, tzinfo=UTC))
        with pytest.raises(StoreUnavailableError):
            await writer.save(
                ReceivedFeedback(
                    id=uuid4(),
                    received_at=datetime(2099, 1, 1, tzinfo=UTC),
                    feedback=GeneralMessage(message="Hello"),
                )
            )
    finally:
        await engine.dispose()
