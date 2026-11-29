"""Create general_messages, the messages of one kind.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "general_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_general_messages_created_at"), "general_messages", ["created_at"])
    op.create_index(op.f("ix_general_messages_email"), "general_messages", ["email"])


def downgrade() -> None:
    op.drop_index(op.f("ix_general_messages_email"), table_name="general_messages")
    op.drop_index(op.f("ix_general_messages_created_at"), table_name="general_messages")
    op.drop_table("general_messages")
