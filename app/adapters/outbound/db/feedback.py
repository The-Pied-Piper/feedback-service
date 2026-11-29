"""Postgres store for received messages: one table for each kind. Implements FeedbackWriter.

The mapping from kind to table lives here and nowhere else. Every statement binds its values as
parameters; no SQL is built from text.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Text, false, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.outbound.db.models import Base
from app.domain.errors import StoreUnavailableError
from app.domain.feedback import (
    BugReport,
    ContentRequest,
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


_TABLES = (BugReportRow, ImprovementRequestRow, ContentRequestRow, GeneralMessageRow)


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


class SqlFeedbackWriter:
    """A failure, including a database that cannot be reached, is re-raised as
    `StoreUnavailableError` without the driver's text, which can hold the message and email being
    saved (`from None` drops the chained exception as well)."""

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
