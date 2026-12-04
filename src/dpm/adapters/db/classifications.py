"""규칙 분류 결과 Sql 리포지토리 (ADR 0010). ORM 행은 domain 객체로 바꿔서만 내보낸다."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import (
    MailClassificationRow,
    MailRow,
    MailThreadRow,
    ThreadAssignmentRow,
    ThreadClassificationRow,
)
from dpm.domain.classification import (
    Candidate,
    MailCategory,
    MailClassification,
    ThreadAssignment,
    ThreadClassification,
    Verdict,
)


class SqlMailClassificationRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def stale_threads(self, rules_hash: str, *, limit: int) -> list[str]:
        tc = ThreadClassificationRow
        stmt = (
            select(MailThreadRow.id)
            .outerjoin(tc, tc.thread_id == MailThreadRow.id)
            .where(
                or_(
                    tc.thread_id.is_(None),
                    tc.rules_hash != rules_hash,
                    tc.mail_count != MailThreadRow.mail_count,
                )
            )
            .order_by(MailThreadRow.last_at.desc(), MailThreadRow.id)
            .limit(limit)
        )
        return list(self._s.scalars(stmt))

    def save(
        self,
        thread: ThreadClassification,
        mails: Sequence[MailClassification],
        *,
        rules_hash: str,
        mail_count: int,
        at: datetime,
    ) -> None:
        self._s.merge(
            ThreadClassificationRow(
                thread_id=thread.thread_id,
                category=thread.category.value,
                project_id=thread.project_id,
                verdict=thread.verdict.value,
                rules_hash=rules_hash,
                mail_count=mail_count,
                classified_at=at,
            )
        )
        for m in mails:
            self._s.merge(
                MailClassificationRow(
                    mail_id=m.mail_id,
                    category=m.category.value,
                    project_id=m.project_id,
                    verdict=m.verdict.value,
                    score=m.score,
                    candidates=[_candidate_out(c) for c in m.candidates],
                    classified_at=at,
                )
            )
        self._s.flush()

    def of_thread(self, thread_id: str) -> ThreadClassification | None:
        row = self._s.get(ThreadClassificationRow, thread_id)
        return None if row is None else thread_classification(row)

    def of_mails(self, thread_id: str) -> dict[str, MailClassification]:
        return self.of_threads([thread_id])

    def of_threads(self, thread_ids: Sequence[str]) -> dict[str, MailClassification]:
        if not thread_ids:
            return {}
        stmt = (
            select(MailClassificationRow)
            .join(MailRow, MailRow.id == MailClassificationRow.mail_id)
            .where(MailRow.thread_id.in_(list(thread_ids)))
        )
        return {r.mail_id: _mail_classification(r) for r in self._s.scalars(stmt)}

    def count_unclassified(self) -> int:
        tc = ThreadClassificationRow
        stmt = (
            select(func.count())
            .select_from(tc)
            .where(tc.category == MailCategory.WORK.value, tc.project_id.is_(None))
        )
        return int(self._s.scalar(stmt) or 0)

    # ------------------------------------------------------------ 사람의 지정

    def assignment(self, thread_id: str) -> ThreadAssignment | None:
        row = self._s.get(ThreadAssignmentRow, thread_id)
        if row is None:
            return None
        return ThreadAssignment(row.thread_id, row.project_id, row.assigned_at)

    def assign(self, assignment: ThreadAssignment) -> None:
        self._s.merge(
            ThreadAssignmentRow(
                thread_id=assignment.thread_id,
                project_id=assignment.project_id,
                assigned_at=assignment.assigned_at,
            )
        )
        self._s.flush()

    def unassign(self, thread_id: str) -> bool:
        row = self._s.get(ThreadAssignmentRow, thread_id)
        if row is None:
            return False
        self._s.delete(row)
        self._s.flush()
        return True

    def clear(self) -> int:
        count = self._s.scalar(select(func.count()).select_from(ThreadClassificationRow)) or 0
        self._s.execute(delete(MailClassificationRow))
        self._s.execute(delete(ThreadClassificationRow))
        self._s.flush()
        return int(count)


def thread_classification(row: ThreadClassificationRow) -> ThreadClassification:
    return ThreadClassification(
        thread_id=row.thread_id,
        category=MailCategory(row.category),
        project_id=row.project_id,
        verdict=Verdict(row.verdict),
    )


def _candidate_out(c: Candidate) -> dict[str, Any]:
    return {"project_id": c.project_id, "score": c.score, "reasons": list(c.reasons)}


def _mail_classification(row: MailClassificationRow) -> MailClassification:
    return MailClassification(
        mail_id=row.mail_id,
        category=MailCategory(row.category),
        project_id=row.project_id,
        verdict=Verdict(row.verdict),
        score=row.score,
        candidates=tuple(
            Candidate(c["project_id"], float(c["score"]), tuple(c["reasons"]))
            for c in row.candidates
        ),
    )
