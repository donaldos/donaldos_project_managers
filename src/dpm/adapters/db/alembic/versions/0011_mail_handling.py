"""처리 기록을 메일 단위로: thread_handling → mail_handling (ADR 0013)

스레드 기록은 그 스레드의 마지막 받은 메일 기록으로 옮긴다.
옛 스레드 기록의 이력(audit_log entity 'mail_handling', id = 스레드)은
'mail_thread_handling' 으로 이름을 바꿔 새 메일 단위 이력(id = 메일)과 섞이지 않게 한다.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUS = "status IN ('waiting', 'reviewing', 'done')"
METHOD = (
    "method IS NULL OR method IN "
    "('mail_reply', 'portal_reply', 'call_meeting', 'no_action', 'other')"
)
OLD_ENTITY = "mail_thread_handling"

# 스레드마다 마지막 받은 메일 (메일 날짜, 없으면 수집 시각 · 같으면 id 큰 것)
_LAST_IN = """
SELECT m.id FROM mails m
WHERE m.thread_id = h.thread_id AND m.direction = 'in' AND m.deleted_at IS NULL
ORDER BY COALESCE(m.sent_at, m.fetched_at) DESC, m.id DESC LIMIT 1
"""


def upgrade() -> None:
    op.create_table(
        "mail_handling",
        sa.Column("mail_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(STATUS, name=op.f("ck_mail_handling_status")),
        sa.CheckConstraint(METHOD, name=op.f("ck_mail_handling_method")),
        sa.ForeignKeyConstraint(
            ["mail_id"],
            ["mails.id"],
            name=op.f("fk_mail_handling_mail_id_mails"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("mail_id", name=op.f("pk_mail_handling")),
    )
    op.create_index(op.f("ix_mail_handling_status"), "mail_handling", ["status"])
    op.execute(
        "INSERT INTO mail_handling (mail_id, status, method, note, updated_at) "
        f"SELECT ({_LAST_IN}), h.status, h.method, h.note, h.updated_at FROM thread_handling h "
        f"WHERE ({_LAST_IN}) IS NOT NULL"
    )
    op.execute(f"UPDATE audit_log SET entity = '{OLD_ENTITY}' WHERE entity = 'mail_handling'")
    op.drop_table("thread_handling")


def downgrade() -> None:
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
    # 메일 기록은 스레드마다 가장 최근 것 하나로 되돌린다
    op.execute(
        "INSERT INTO thread_handling (thread_id, status, method, note, updated_at) "
        "SELECT m.thread_id, h.status, h.method, h.note, h.updated_at "
        "FROM mail_handling h JOIN mails m ON m.id = h.mail_id "
        "WHERE h.updated_at = (SELECT MAX(h2.updated_at) FROM mail_handling h2 "
        "JOIN mails m2 ON m2.id = h2.mail_id WHERE m2.thread_id = m.thread_id) "
        "GROUP BY m.thread_id"
    )
    op.execute("DELETE FROM audit_log WHERE entity = 'mail_handling'")
    op.execute(f"UPDATE audit_log SET entity = 'mail_handling' WHERE entity = '{OLD_ENTITY}'")
    op.drop_table("mail_handling")
