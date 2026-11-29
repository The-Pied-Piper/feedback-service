"""Create content_requests, the messages of one kind.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "content_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("organisation", sa.Text(), nullable=True),
        sa.Column("where_it_appears", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_content_requests_created_at"), "content_requests", ["created_at"])
    op.create_index(op.f("ix_content_requests_email"), "content_requests", ["email"])


def downgrade() -> None:
    op.drop_index(op.f("ix_content_requests_email"), table_name="content_requests")
    op.drop_index(op.f("ix_content_requests_created_at"), table_name="content_requests")
    op.drop_table("content_requests")
