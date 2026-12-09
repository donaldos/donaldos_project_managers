"""메일 처리 기록 Sql 리포지토리 (ADR 0013) — 받은 메일 한 통마다."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import MailHandlingRow, MailRow
from dpm.domain.mail_handling import HandlingStatus, MailHandling, ResolutionMethod


class SqlMailHandlingRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, mail_id: str) -> MailHandling | None:
        row = self._s.get(MailHandlingRow, mail_id)
        return None if row is None else mail_handling(row)

    def of_threads(self, thread_ids: Sequence[str]) -> dict[str, MailHandling]:
        if not thread_ids:
            return {}
        stmt = (
            select(MailHandlingRow)
            .join(MailRow, MailRow.id == MailHandlingRow.mail_id)
            .where(MailRow.thread_id.in_(list(thread_ids)))
        )
        return {r.mail_id: mail_handling(r) for r in self._s.scalars(stmt)}

    def save(self, handling: MailHandling) -> None:
        row = self._s.get(MailHandlingRow, handling.mail_id)
        if row is None:
            row = MailHandlingRow(mail_id=handling.mail_id)
            self._s.add(row)
        row.status = handling.status.value
        row.method = handling.method.value if handling.method else None
        row.note = handling.note
        row.updated_at = handling.updated_at
        self._s.flush()


def mail_handling(row: MailHandlingRow) -> MailHandling:
    return MailHandling(
        mail_id=row.mail_id,
        status=HandlingStatus(row.status),
        method=ResolutionMethod(row.method) if row.method else None,
        note=row.note,
        updated_at=row.updated_at,
    )
