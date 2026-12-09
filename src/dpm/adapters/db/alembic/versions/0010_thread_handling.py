"""메일 스레드 처리 기록: thread_handling (ADR 0013)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUS = "status IN ('waiting', 'reviewing', 'done')"
METHOD = (
    "method IS NULL OR method IN "
    "('mail_reply', 'portal_reply', 'call_meeting', 'no_action', 'other')"
)


def upgrade() -> None:
    op.create_table(
        "thread_handling",
        sa.Column("thread_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(STATUS, name=op.f("ck_thread_handling_status")),
        sa.CheckConstraint(METHOD, name=op.f("ck_thread_handling_method")),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["mail_threads.id"],
            name=op.f("fk_thread_handling_thread_id_mail_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("thread_id", name=op.f("pk_thread_handling")),
    )
    op.create_index(op.f("ix_thread_handling_status"), "thread_handling", ["status"])


def downgrade() -> None:
    op.drop_table("thread_handling")
