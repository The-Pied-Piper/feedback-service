"""Postgres store for received messages: one table for each kind.

Implements FeedbackWriter, FeedbackPurger and FeedbackReader.

The mapping from kind to table lives here and nowhere else. Every statement binds its values as
parameters; no SQL is built from text.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, delete, false, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.outbound.db.models import Base
from app.domain.errors import StoreUnavailableError
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    Feedback,
    GeneralMessage,
    ImprovementRequest,
    ReceivedFeedback,
)


class _MessageColumns:
    """What every table holds: id, arrival time, whether we have read it, and the email."""

    id: Mapped[UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    reviewed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    email: Mapped[str | None] = mapped_column(Text, index=True)
    message: Mapped[str] = mapped_column(Text)


class BugReportRow(_MessageColumns, Base):
    __tablename__ = "bug_reports"

    page_address: Mapped[str | None] = mapped_column(Text)


class ImprovementRequestRow(_MessageColumns, Base):
    __tablename__ = "improvement_requests"

    benefit: Mapped[str | None] = mapped_column(Text)


class ContentRequestRow(_MessageColumns, Base):
    __tablename__ = "content_requests"

    organisation: Mapped[str | None] = mapped_column(Text)
    where_it_appears: Mapped[str | None] = mapped_column(Text)


class GeneralMessageRow(_MessageColumns, Base):
    __tablename__ = "general_messages"


type _Row = BugReportRow | ImprovementRequestRow | ContentRequestRow | GeneralMessageRow
_TABLES: tuple[type[_Row], ...] = (
    BugReportRow,
    ImprovementRequestRow,
    ContentRequestRow,
    GeneralMessageRow,
)


def _row(received: ReceivedFeedback) -> Base:
    common = {
        "id": received.id,
        "created_at": received.received_at,
        "email": received.feedback.email,
        "message": received.feedback.message,
    }
    match received.feedback:
        case BugReport(page_address=page_address):
            return BugReportRow(**common, page_address=page_address)
        case ImprovementRequest(benefit=benefit):
            return ImprovementRequestRow(**common, benefit=benefit)
        case ContentRequest(organisation=organisation, where_it_appears=where_it_appears):
            return ContentRequestRow(
                **common, organisation=organisation, where_it_appears=where_it_appears
            )
        case GeneralMessage():
            return GeneralMessageRow(**common)
        case other:
            raise TypeError(f"no table for {type(other).__name__}")


def _received(row: _Row) -> ReceivedFeedback:
    """The domain message a stored row holds; the row's own class says which kind it is."""
    feedback: Feedback
    match row:
        case BugReportRow():
            feedback = BugReport(
                message=row.message, email=row.email, page_address=row.page_address
            )
        case ImprovementRequestRow():
            feedback = ImprovementRequest(message=row.message, email=row.email, benefit=row.benefit)
        case ContentRequestRow():
            feedback = ContentRequest(
                message=row.message,
                email=row.email,
                organisation=row.organisation,
                where_it_appears=row.where_it_appears,
            )
        case GeneralMessageRow():
            feedback = GeneralMessage(message=row.message, email=row.email)
    return ReceivedFeedback(id=row.id, received_at=row.created_at, feedback=feedback)


class SqlFeedbackStore:
    """A failure, including a database that cannot be reached, is re-raised as
    `StoreUnavailableError` without the driver's text, which can hold the message and email being
    saved (`from None` drops the chained exception as well). Deleting is never reported as done
    when it was not: the error is raised and the transaction rolled back, so all four tables or
    none."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def save(self, received: ReceivedFeedback) -> None:
        try:
            async with self._session_factory() as session, session.begin():
                session.add(_row(received))
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The message could not be saved.") from None

    async def count_since(self, since: datetime) -> int:
        try:
            async with self._session_factory() as session:
                counts = [
                    await session.scalar(
                        select(func.count()).select_from(table).where(table.created_at >= since)
                    )
                    for table in _TABLES
                ]
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The messages could not be counted.") from None
        return sum(count or 0 for count in counts)

    async def delete_older_than(self, cutoff: datetime) -> None:
        try:
            async with self._session_factory() as session, session.begin():
                for table in _TABLES:
                    await session.execute(delete(table).where(table.created_at < cutoff))
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The old messages could not be deleted.") from None

    async def delete_by_email(self, email: str) -> None:
        # Stored emails are lowercase (the domain makes them so); the caller's is too.
        try:
            async with self._session_factory() as session, session.begin():
                for table in _TABLES:
                    await session.execute(delete(table).where(table.email == email))
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The messages could not be deleted.") from None

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        try:
            async with self._session_factory() as session:
                rows: list[_Row] = []
                for table in _TABLES:
                    rows.extend(
                        await session.scalars(select(table).where(table.reviewed.is_(False)))
                    )
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The messages could not be read.") from None
        return sorted((_received(row) for row in rows), key=lambda r: (r.received_at, r.id))

    async def mark_reviewed(self, id: UUID) -> bool:
        try:
            async with self._session_factory() as session, session.begin():
                found = False
                for table in _TABLES:
                    marked = await session.scalar(
                        update(table)
                        .where(table.id == id)
                        .values(reviewed=True)
                        .returning(table.id)
                    )
                    found = found or marked is not None
        except (SQLAlchemyError, OSError):
            raise StoreUnavailableError("The message could not be marked.") from None
        return found
