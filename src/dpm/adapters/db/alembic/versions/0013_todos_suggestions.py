"""Todo·AI 제안함 (4-1·4-2, ADR 0003·0015)

todos: 할 일 한 건 — 담당(나/상대)·상태·우선순위·기한·프로젝트·출처(메일/직접).
suggestions: AI 제안 한 건 — 종류(지금은 todo)·근거 메일·내용 JSON·검토 상태·같은 제안 열쇠.
이미 저장된 AI 정리(mail_digests)의 할 일 후보는 검토 대기 제안으로 채운다.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10
"""

import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _one_of(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "todos",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("owner", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("priority", sa.String(length=10), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("due", sa.Date(), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("mail_id", sa.String(length=36), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(_one_of("owner", ["me", "other"]), name=op.f("ck_todos_owner")),
        sa.CheckConstraint(
            _one_of("status", ["open", "done", "dropped"]), name=op.f("ck_todos_status")
        ),
        sa.CheckConstraint(
            _one_of("priority", ["high", "medium", "low"]), name=op.f("ck_todos_priority")
        ),
        sa.CheckConstraint(_one_of("source", ["mail", "manual"]), name=op.f("ck_todos_source")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_todos_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["mail_id"], ["mails.id"], name=op.f("fk_todos_mail_id_mails"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_todos")),
    )
    op.create_index(op.f("ix_todos_status_due"), "todos", ["status", "due"])
    op.create_index(op.f("ix_todos_project_id"), "todos", ["project_id"])
    op.create_index(op.f("ix_todos_mail_id"), "todos", ["mail_id"])

    op.create_table(
        "suggestions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("mail_id", sa.String(length=36), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("result_id", sa.String(length=36), nullable=True),
        sa.CheckConstraint(_one_of("kind", ["todo"]), name=op.f("ck_suggestions_kind")),
        sa.CheckConstraint(
            _one_of("status", ["pending", "accepted", "edited", "dismissed"]),
            name=op.f("ck_suggestions_status"),
        ),
        sa.ForeignKeyConstraint(
            ["mail_id"],
            ["mails.id"],
            name=op.f("fk_suggestions_mail_id_mails"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suggestions")),
        sa.UniqueConstraint("key", name=op.f("uq_suggestions_key")),
    )
    op.create_index(op.f("ix_suggestions_mail_id"), "suggestions", ["mail_id"])
    op.create_index(
        op.f("ix_suggestions_status_created_at"), "suggestions", ["status", "created_at"]
    )
    _fill_from_digests()


def _key(mail_id: str, text: str) -> str:
    """domain.suggestions.suggestion_key 와 같은 식 (종류 todo). 마이그레이션은 고정해 둔다."""
    norm = " ".join(text.split()).casefold()
    return hashlib.sha256(f"todo\n{mail_id}\n{norm}".encode()).hexdigest()[:32]


def _fill_from_digests() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT mail_id, data, created_at FROM mail_digests")).all()
    insert = sa.text(
        "INSERT INTO suggestions (id, kind, mail_id, key, payload, status, created_at) "
        "VALUES (:id, 'todo', :mail_id, :key, :payload, 'pending', :created_at)"
    )
    seen: set[str] = set()
    for mail_id, raw, created_at in rows:
        data: dict[str, Any] = json.loads(raw) if isinstance(raw, str) else raw
        for todo in data.get("todos") or []:
            text = str(todo.get("text", "")).strip()
            key = _key(mail_id, text)
            if not text or key in seen:
                continue
            seen.add(key)
            payload = {
                "text": text,
                "owner": todo.get("owner") or "unknown",
                "due": todo.get("due") or "",
            }
            bind.execute(
                insert,
                {
                    "id": str(uuid.uuid4()),
                    "mail_id": mail_id,
                    "key": key,
                    "payload": json.dumps(payload, ensure_ascii=False),
                    "created_at": created_at,
                },
            )


def downgrade() -> None:
    op.drop_index(op.f("ix_suggestions_status_created_at"), table_name="suggestions")
    op.drop_index(op.f("ix_suggestions_mail_id"), table_name="suggestions")
    op.drop_table("suggestions")
    op.drop_index(op.f("ix_todos_mail_id"), table_name="todos")
    op.drop_index(op.f("ix_todos_project_id"), table_name="todos")
    op.drop_index(op.f("ix_todos_status_due"), table_name="todos")
    op.drop_table("todos")
