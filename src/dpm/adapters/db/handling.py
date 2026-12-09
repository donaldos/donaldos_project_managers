"""메일 스레드 처리 기록 Sql 리포지토리 (ADR 0013)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import ThreadHandlingRow
from dpm.domain.mail_handling import HandlingStatus, ResolutionMethod, ThreadHandling


class SqlMailHandlingRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, thread_id: str) -> ThreadHandling | None:
        row = self._s.get(ThreadHandlingRow, thread_id)
        return None if row is None else thread_handling(row)

    def of_threads(self, thread_ids: Sequence[str]) -> dict[str, ThreadHandling]:
        if not thread_ids:
            return {}
        stmt = select(ThreadHandlingRow).where(ThreadHandlingRow.thread_id.in_(list(thread_ids)))
        return {r.thread_id: thread_handling(r) for r in self._s.scalars(stmt)}

    def save(self, handling: ThreadHandling) -> None:
        row = self._s.get(ThreadHandlingRow, handling.thread_id)
        if row is None:
            row = ThreadHandlingRow(thread_id=handling.thread_id)
            self._s.add(row)
        row.status = handling.status.value
        row.method = handling.method.value if handling.method else None
        row.note = handling.note
        row.updated_at = handling.updated_at
        self._s.flush()


def thread_handling(row: ThreadHandlingRow) -> ThreadHandling:
    return ThreadHandling(
        thread_id=row.thread_id,
        status=HandlingStatus(row.status),
        method=ResolutionMethod(row.method) if row.method else None,
        note=row.note,
        updated_at=row.updated_at,
    )
