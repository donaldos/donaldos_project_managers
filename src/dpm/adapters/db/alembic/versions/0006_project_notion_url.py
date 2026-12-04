"""프로젝트 Notion 링크: projects.notion_url

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 기존 프로젝트는 빈 값('') — NOT NULL 열을 추가하므로 server_default 가 필요하다
    with op.batch_alter_table("projects") as batch:
        batch.add_column(
            sa.Column("notion_url", sa.String(length=500), server_default="", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("notion_url")
