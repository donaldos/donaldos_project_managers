"""SQLAlchemy 리포지토리 — ORM 행 ↔ domain 객체 변환."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import AppMetaRow, AuditLogRow, JobRunRow
from dpm.domain.audit import AuditEntry
from dpm.domain.jobs import JobRun


class SqlAppMetaRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, key: str) -> str | None:
        row = self._s.get(AppMetaRow, key)
        return None if row is None else row.value

    def set(self, key: str, value: str) -> None:
        self._s.merge(AppMetaRow(key=key, value=value))


class SqlJobRunRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, run: JobRun) -> JobRun:
        row = JobRunRow(
            job=run.job,
            started_at=run.started_at,
            finished_at=run.finished_at,
            ok=run.ok,
            summary=run.summary,
            error=run.error,
        )
        self._s.add(row)
        self._s.flush()  # id 채우기
        return _job_run(row)

    def update(self, run: JobRun) -> None:
        row = self._s.get(JobRunRow, run.id) if run.id is not None else None
        if row is None:
            raise LookupError(f"job_run 이 없습니다: id={run.id}")
        row.finished_at = run.finished_at
        row.ok = run.ok
        row.summary = run.summary
        row.error = run.error

    def get(self, run_id: int) -> JobRun | None:
        row = self._s.get(JobRunRow, run_id)
        return None if row is None else _job_run(row)

    def recent(self, *, limit: int = 50, job: str | None = None) -> list[JobRun]:
        stmt = select(JobRunRow).order_by(JobRunRow.started_at.desc(), JobRunRow.id.desc())
        if job is not None:
            stmt = stmt.where(JobRunRow.job == job)
        return [_job_run(r) for r in self._s.scalars(stmt.limit(limit))]

    def running(self) -> list[JobRun]:
        stmt = (
            select(JobRunRow)
            .where(JobRunRow.finished_at.is_(None))
            .order_by(JobRunRow.started_at, JobRunRow.id)
        )
        return [_job_run(r) for r in self._s.scalars(stmt)]


class SqlAuditLogRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, entry: AuditEntry) -> AuditEntry:
        row = AuditLogRow(
            entity=entry.entity,
            entity_id=entry.entity_id,
            action=entry.action,
            diff=dict(entry.diff),
            at=entry.at,
        )
        self._s.add(row)
        self._s.flush()
        return _audit(row)

    def list_for(self, entity: str, entity_id: str) -> list[AuditEntry]:
        stmt = (
            select(AuditLogRow)
            .where(AuditLogRow.entity == entity, AuditLogRow.entity_id == entity_id)
            .order_by(AuditLogRow.at, AuditLogRow.id)
        )
        return [_audit(r) for r in self._s.scalars(stmt)]


def _job_run(row: JobRunRow) -> JobRun:
    return JobRun(
        id=row.id,
        job=row.job,
        started_at=row.started_at,
        finished_at=row.finished_at,
        ok=row.ok,
        summary=row.summary,
        error=row.error,
    )


def _audit(row: AuditLogRow) -> AuditEntry:
    return AuditEntry(
        id=row.id,
        entity=row.entity,
        entity_id=row.entity_id,
        action=row.action,
        diff=dict(row.diff),
        at=row.at,
    )
