"""메일 규칙 분류 결과: thread_classifications, mail_classifications (ADR 0010)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORY = "category IN ('work', 'note', 'ad', 'other')"
VERDICT = "verdict IN ('manual', 'rule', 'thread', 'ambiguous', 'none')"


def upgrade() -> None:
    op.create_table(
        "thread_classifications",
        sa.Column("thread_id", sa.String(length=36), nullable=False),
        sa.Column("category", sa.String(length=10), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("verdict", sa.String(length=10), nullable=False),
        sa.Column("rules_hash", sa.String(length=16), nullable=False),
        sa.Column("mail_count", sa.Integer(), nullable=False),
        sa.Column("classified_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(CATEGORY, name=op.f("ck_thread_classifications_category")),
        sa.CheckConstraint(VERDICT, name=op.f("ck_thread_classifications_verdict")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_thread_classifications_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["mail_threads.id"],
            name=op.f("fk_thread_classifications_thread_id_mail_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("thread_id", name=op.f("pk_thread_classifications")),
    )
    op.create_index(
        op.f("ix_thread_classifications_project_id"), "thread_classifications", ["project_id"]
    )
    op.create_table(
        "mail_classifications",
        sa.Column("mail_id", sa.String(length=36), nullable=False),
        sa.Column("category", sa.String(length=10), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("verdict", sa.String(length=10), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("classified_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(CATEGORY, name=op.f("ck_mail_classifications_category")),
        sa.CheckConstraint(VERDICT, name=op.f("ck_mail_classifications_verdict")),
        sa.ForeignKeyConstraint(
            ["mail_id"],
            ["mails.id"],
            name=op.f("fk_mail_classifications_mail_id_mails"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_mail_classifications_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("mail_id", name=op.f("pk_mail_classifications")),
    )
    op.create_index(
        op.f("ix_mail_classifications_project_id"), "mail_classifications", ["project_id"]
    )


def downgrade() -> None:
    op.drop_table("mail_classifications")
    op.drop_table("thread_classifications")
