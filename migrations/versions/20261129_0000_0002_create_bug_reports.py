"""Create bug_reports, the messages of one kind.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bug_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("page_address", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_bug_reports_created_at"), "bug_reports", ["created_at"])
    op.create_index(op.f("ix_bug_reports_email"), "bug_reports", ["email"])


def downgrade() -> None:
    op.drop_index(op.f("ix_bug_reports_email"), table_name="bug_reports")
    op.drop_index(op.f("ix_bug_reports_created_at"), table_name="bug_reports")
    op.drop_table("bug_reports")
