"""The Postgres writer, against the dev database (skipped when none is reachable)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, inspect, select, text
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
# A moment far from any real row, so counts see only what a test saved.
BASE_TIME = datetime(2099, 1, 1, tzinfo=UTC) + timedelta(minutes=uuid4().int % 100000)


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_engine(Settings())
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT 1"))
            # The tables come from the migrations. Create the missing ones here, and drop only
            # those afterwards, so a later `alembic upgrade head` still works.
            existing = await connection.run_sync(
                lambda sync: {name for name in inspect(sync).get_table_names()}
            )
            missing = [
                Base.metadata.tables[t.__tablename__]
                for t in TABLES
                if t.__tablename__ not in existing
            ]
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, missing))
    except OSError:
        await engine.dispose()
        pytest.skip("no database reachable")
    yield engine
    async with engine.begin() as connection:
        for table in TABLES:
            await connection.execute(delete(table).where(table.created_at >= BASE_TIME))
        await connection.run_sync(lambda sync: Base.metadata.drop_all(sync, missing))
    await engine.dispose()


@pytest.fixture
def writer(engine: AsyncEngine) -> SqlFeedbackWriter:
    return SqlFeedbackWriter(create_session_factory(engine))


def received(
    feedback: BugReport | ImprovementRequest | ContentRequest | GeneralMessage, minutes: int = 0
) -> ReceivedFeedback:
    return ReceivedFeedback(
        id=uuid4(), received_at=BASE_TIME + timedelta(minutes=minutes), feedback=feedback
    )


async def rows[T: Row](engine: AsyncEngine, table: type[T], id_: UUID) -> list[T]:
    async with create_session_factory(engine)() as session:
        result = await session.execute(select(table).where(table.id == id_))
        return list(result.scalars().all())


async def test_each_kind_goes_to_its_own_table_with_its_own_columns(
    writer: SqlFeedbackWriter, engine: AsyncEngine
) -> None:
    bug = received(BugReport(message="Wrong", page_address="/ontario/", email="a@b.ca"))
    improvement = received(ImprovementRequest(message="More", benefit="Faster"))
    content = received(
        ContentRequest(
            message="May we?", email="c@d.ca", organisation="A Club", where_it_appears="Newsletter"
        )
    )
    general = received(GeneralMessage(message="Hello"))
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
    writer: SqlFeedbackWriter,
) -> None:
    await writer.save(received(BugReport(message="Old"), minutes=-90))
    await writer.save(received(BugReport(message="In"), minutes=-30))
    await writer.save(received(ImprovementRequest(message="In"), minutes=-20))
    await writer.save(received(ContentRequest(message="In", email="a@b.ca"), minutes=-10))
    await writer.save(received(GeneralMessage(message="In"), minutes=0))

    assert await writer.count_since(BASE_TIME - timedelta(hours=1)) == 4
    assert await writer.count_since(BASE_TIME) == 1
    assert await writer.count_since(BASE_TIME + timedelta(minutes=1)) == 0


async def test_a_message_made_of_sql_is_stored_and_read_back_unchanged(
    writer: SqlFeedbackWriter, engine: AsyncEngine
) -> None:
    attack = "'; DROP TABLE general_messages; --\" OR 1=1; SELECT pg_sleep(1) /* \\ $1 %s :id */"
    item = received(GeneralMessage(message=attack, email="x'y@z.ca"))

    await writer.save(item)

    [row] = await rows(engine, GeneralMessageRow, item.id)
    assert row.message == attack
    assert row.email == "x'y@z.ca"
    assert await writer.count_since(BASE_TIME) == 1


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
