"""SQLAlchemy 리포지토리 — ORM 행 ↔ domain 객체 변환."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import (
    AppMetaRow,
    AuditLogRow,
    ContactRow,
    JobRunRow,
    OrganizationDomainRow,
    OrganizationRow,
    ProjectRow,
)
from dpm.domain.audit import AuditEntry
from dpm.domain.jobs import JobRun
from dpm.domain.organizations import Organization, OrgKind
from dpm.domain.projects import Priority, Project, ProjectStatus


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

    def last_ok(self, job: str) -> JobRun | None:
        stmt = (
            select(JobRunRow)
            .where(JobRunRow.job == job, JobRunRow.ok.is_(True))
            .order_by(JobRunRow.started_at.desc(), JobRunRow.id.desc())
            .limit(1)
        )
        row = self._s.scalars(stmt).first()
        return None if row is None else _job_run(row)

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

    def recent(self, *, limit: int = 100, entity: str | None = None) -> list[AuditEntry]:
        stmt = select(AuditLogRow).order_by(AuditLogRow.at.desc(), AuditLogRow.id.desc())
        if entity is not None:
            stmt = stmt.where(AuditLogRow.entity == entity)
        return [_audit(r) for r in self._s.scalars(stmt.limit(limit))]


class SqlOrganizationRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, org: Organization) -> None:
        row = OrganizationRow(id=org.id, created_at=org.created_at)
        _fill_org(row, org)
        self._s.add(row)
        self._s.flush()

    def update(self, org: Organization) -> None:
        row = self._s.get(OrganizationRow, org.id)
        if row is None:
            raise LookupError(f"조직이 없습니다: id={org.id}")
        _fill_org(row, org)
        self._s.flush()

    def delete(self, org_id: str) -> None:
        row = self._s.get(OrganizationRow, org_id)
        if row is None:
            raise LookupError(f"조직이 없습니다: id={org_id}")
        self._s.delete(row)
        self._s.flush()

    def get(self, org_id: str) -> Organization | None:
        row = self._s.get(OrganizationRow, org_id)
        return None if row is None else _organization(row)

    def get_by_name(self, name: str) -> Organization | None:
        row = self._s.scalar(select(OrganizationRow).where(OrganizationRow.name == name))
        return None if row is None else _organization(row)

    def domain_owners(self, domains: Iterable[str]) -> dict[str, str]:
        wanted = list(domains)
        if not wanted:
            return {}
        stmt = select(OrganizationDomainRow).where(OrganizationDomainRow.domain.in_(wanted))
        return {r.domain: r.org_id for r in self._s.scalars(stmt)}

    def find(self, *, archived: bool | None = False) -> list[Organization]:
        stmt = archived_filter(select(OrganizationRow), OrganizationRow, archived)
        stmt = stmt.order_by(OrganizationRow.name, OrganizationRow.id)
        return [_organization(r) for r in self._s.scalars(stmt)]


def _fill_org(row: OrganizationRow, org: Organization) -> None:
    row.name = org.name
    row.kind = org.kind.value
    row.note = org.note
    row.archived_at = org.archived_at
    row.updated_at = org.updated_at
    # 도메인 목록은 차이만 반영한다
    # (지우고 다시 넣으면 같은 PK 의 INSERT 가 DELETE 보다 먼저 실행돼 충돌한다)
    existing = {d.domain: d for d in row.domains}
    for gone in set(existing) - set(org.domains):
        row.domains.remove(existing[gone])
    for position, domain in enumerate(org.domains):
        if domain in existing:
            existing[domain].position = position
        else:
            row.domains.append(OrganizationDomainRow(domain=domain, position=position))


class SqlProjectRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, project: Project) -> None:
        row = ProjectRow(id=project.id, created_at=project.created_at)
        _fill_project(row, project)
        self._s.add(row)
        self._s.flush()

    def update(self, project: Project) -> None:
        row = self._s.get(ProjectRow, project.id)
        if row is None:
            raise LookupError(f"프로젝트가 없습니다: id={project.id}")
        _fill_project(row, project)
        self._s.flush()

    def delete(self, project_id: str) -> None:
        row = self._s.get(ProjectRow, project_id)
        if row is None:
            raise LookupError(f"프로젝트가 없습니다: id={project_id}")
        self._s.delete(row)
        self._s.flush()

    def get(self, project_id: str) -> Project | None:
        row = self._s.get(ProjectRow, project_id)
        return None if row is None else _project(row)

    def get_by_code(self, code: str) -> Project | None:
        row = self._s.scalar(select(ProjectRow).where(ProjectRow.code == code))
        return None if row is None else _project(row)

    def find(
        self,
        *,
        archived: bool | None = False,
        status: ProjectStatus | None = None,
        org_id: str | None = None,
    ) -> list[Project]:
        stmt = archived_filter(select(ProjectRow), ProjectRow, archived)
        if status is not None:
            stmt = stmt.where(ProjectRow.status == status.value)
        if org_id is not None:
            stmt = stmt.where(ProjectRow.org_id == org_id)
        stmt = stmt.order_by(ProjectRow.sort_order, ProjectRow.created_at, ProjectRow.id)
        return [_project(r) for r in self._s.scalars(stmt)]

    def count_by_org(self, org_id: str) -> int:
        stmt = select(func.count()).select_from(ProjectRow).where(ProjectRow.org_id == org_id)
        return self._s.scalar(stmt) or 0

    def max_sort_order(self) -> int:
        return self._s.scalar(select(func.max(ProjectRow.sort_order))) or 0

    def types(self) -> list[str]:
        stmt = select(ProjectRow.type).where(ProjectRow.type != "").distinct()
        return sorted(self._s.scalars(stmt))


def _fill_project(row: ProjectRow, p: Project) -> None:
    row.code = p.code
    row.name = p.name
    row.org_id = p.org_id
    row.type = p.type
    row.status = p.status.value
    row.priority = p.priority.value
    row.start_date = p.start_date
    row.end_date = p.end_date
    row.description = p.description
    row.notion_url = p.notion_url
    row.sort_order = p.sort_order
    row.archived_at = p.archived_at
    row.updated_at = p.updated_at


def archived_filter[T: (OrganizationRow, ProjectRow, ContactRow)](
    stmt: Select[T], model: type[T], archived: bool | None
) -> Select[T]:
    if archived is None:
        return stmt
    column = model.archived_at
    return stmt.where(column.is_not(None) if archived else column.is_(None))


def _organization(row: OrganizationRow) -> Organization:
    return Organization(
        id=row.id,
        name=row.name,
        kind=OrgKind(row.kind),
        domains=tuple(d.domain for d in row.domains),
        note=row.note,
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _project(row: ProjectRow) -> Project:
    return Project(
        id=row.id,
        code=row.code,
        name=row.name,
        org_id=row.org_id,
        type=row.type,
        status=ProjectStatus(row.status),
        priority=Priority(row.priority),
        start_date=row.start_date,
        end_date=row.end_date,
        description=row.description,
        notion_url=row.notion_url,
        sort_order=row.sort_order,
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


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
