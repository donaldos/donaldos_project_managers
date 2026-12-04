"""메일 수집: mail_accounts, mail_threads, mails

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mail_accounts",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("first_fetch_at", sa.DateTime(), nullable=False),
        sa.Column("last_fetch_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_mail_accounts")),
    )
    op.create_table(
        "mail_threads",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("subject_key", sa.Text(), nullable=False),
        sa.Column("first_at", sa.DateTime(), nullable=False),
        sa.Column("last_at", sa.DateTime(), nullable=False),
        sa.Column("mail_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mail_threads")),
    )
    op.create_index(op.f("ix_mail_threads_last_at"), "mail_threads", ["last_at"])
    op.create_index(
        op.f("ix_mail_threads_subject_key_last_at"), "mail_threads", ["subject_key", "last_at"]
    )
    op.create_table(
        "mails",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account", sa.String(length=100), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("folder", sa.String(length=10), nullable=False),
        sa.Column("direction", sa.String(length=3), nullable=False),
        sa.Column("message_id", sa.String(length=500), nullable=False),
        sa.Column("thread_id", sa.String(length=36), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("from_email", sa.String(length=254), nullable=False),
        sa.Column("from_name", sa.String(length=200), nullable=False),
        sa.Column("to_addrs", sa.JSON(), nullable=False),
        sa.Column("cc_addrs", sa.JSON(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("in_reply_to", sa.String(length=500), nullable=False),
        sa.Column("references", sa.JSON(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("attachments", sa.JSON(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("folder IN ('inbox', 'sent')", name=op.f("ck_mails_folder")),
        sa.CheckConstraint("direction IN ('in', 'out')", name=op.f("ck_mails_direction")),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["mail_threads.id"],
            name=op.f("fk_mails_thread_id_mail_threads"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mails")),
        sa.UniqueConstraint("message_id", name=op.f("uq_mails_message_id")),
    )
    op.create_index(op.f("ix_mails_account"), "mails", ["account"])
    op.create_index(op.f("ix_mails_from_email"), "mails", ["from_email"])
    op.create_index(op.f("ix_mails_in_reply_to"), "mails", ["in_reply_to"])
    op.create_index(op.f("ix_mails_sent_at"), "mails", ["sent_at"])
    op.create_index(op.f("ix_mails_thread_id"), "mails", ["thread_id"])


def downgrade() -> None:
    op.drop_table("mails")
    op.drop_table("mail_threads")
    op.drop_table("mail_accounts")
