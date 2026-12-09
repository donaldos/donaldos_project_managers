"""받은 메일 AI 정리·AI 사용량 Sql 리포지토리 (ADR 0014)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import AiUsageRow, MailDigestRow, MailRow
from dpm.domain.ai_usage import AiUsage
from dpm.domain.mail_digest import MailDigest, digest_from_data


class SqlMailDigestRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, mail_id: str) -> MailDigest | None:
        row = self._s.get(MailDigestRow, mail_id)
        return None if row is None else _digest(row)

    def of_thread(self, thread_id: str) -> dict[str, MailDigest]:
        stmt = (
            select(MailDigestRow)
            .join(MailRow, MailRow.id == MailDigestRow.mail_id)
            .where(MailRow.thread_id == thread_id)
        )
        return {r.mail_id: _digest(r) for r in self._s.scalars(stmt)}

    def save(self, digest: MailDigest) -> None:
        row = self._s.get(MailDigestRow, digest.mail_id)
        if row is None:
            row = MailDigestRow(mail_id=digest.mail_id)
            self._s.add(row)
        row.data = digest.to_data()
        row.model = digest.model
        row.prompt_version = digest.prompt_version
        row.input_hash = digest.input_hash
        row.used_body = digest.used_body
        row.created_at = digest.created_at
        self._s.flush()


class SqlAiUsageRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, usage: AiUsage) -> None:
        self._s.add(
            AiUsageRow(
                at=usage.at,
                feature=usage.feature,
                model=usage.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
            )
        )
        self._s.flush()

    def cost_since(self, at: datetime) -> float:
        stmt = select(func.coalesce(func.sum(AiUsageRow.cost_usd), 0.0)).where(AiUsageRow.at >= at)
        return float(self._s.scalar(stmt) or 0.0)


def _digest(row: MailDigestRow) -> MailDigest:
    return digest_from_data(
        row.data,
        mail_id=row.mail_id,
        model=row.model,
        prompt_version=row.prompt_version,
        input_hash=row.input_hash,
        used_body=row.used_body,
        created_at=row.created_at,
    )
