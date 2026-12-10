"""`UnitOfWork` 메모리 구현 — 서비스 단위 테스트용.

commit 해야만 저장소(`MemoryStore`)에 반영되고, commit 없이 블록을 나가면 버려진다
(실제 UoW 와 같은 규칙).
엔티티가 불변(frozen dataclass)이므로 dict 를 얕게 복사하는 것으로 충분하다.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from types import TracebackType
from typing import Self

from dpm.domain.audit import AuditEntry
from dpm.domain.contacts import Contact
from dpm.domain.jobs import JobRun
from dpm.domain.members import ProjectMember
from dpm.domain.organizations import Organization
from dpm.domain.profile import Profile
from dpm.domain.projects import Project, ProjectStatus
from dpm.domain.traits import ProjectTrait, TraitKind


@dataclass
class MemoryStore:
    meta: dict[str, str] = field(default_factory=dict)
    job_runs: dict[int, JobRun] = field(default_factory=dict)
    audit: list[AuditEntry] = field(default_factory=list)
    organizations: dict[str, Organization] = field(default_factory=dict)
    projects: dict[str, Project] = field(default_factory=dict)
    contacts: dict[str, Contact] = field(default_factory=dict)
    members: dict[tuple[str, str], ProjectMember] = field(default_factory=dict)
    traits: list[ProjectTrait] = field(default_factory=list)
    profile: Profile | None = None
    commits: int = 0

    def copy(self) -> MemoryStore:
        return MemoryStore(
            meta=dict(self.meta),
            job_runs=dict(self.job_runs),
            audit=list(self.audit),
            organizations=dict(self.organizations),
            projects=dict(self.projects),
            contacts=dict(self.contacts),
            members=dict(self.members),
            traits=list(self.traits),
            profile=self.profile,
            commits=self.commits,
        )


class MemoryMeta:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def get(self, key: str) -> str | None:
        return self._s.meta.get(key)

    def set(self, key: str, value: str) -> None:
        self._s.meta[key] = value


class MemoryJobRuns:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, run: JobRun) -> JobRun:
        saved = replace(run, id=max(self._s.job_runs, default=0) + 1)
        self._s.job_runs[saved.id or 0] = saved
        return saved

    def update(self, run: JobRun) -> None:
        if run.id not in self._s.job_runs:
            raise LookupError(run.id)
        self._s.job_runs[run.id] = run

    def get(self, run_id: int) -> JobRun | None:
        return self._s.job_runs.get(run_id)

    def recent(self, *, limit: int = 50, job: str | None = None) -> list[JobRun]:
        runs = [r for r in self._s.job_runs.values() if job is None or r.job == job]
        return sorted(runs, key=lambda r: (r.started_at, r.id or 0), reverse=True)[:limit]

    def last_ok(self, job: str) -> JobRun | None:
        return next((r for r in self.recent(limit=10**9, job=job) if r.ok), None)

    def running(self) -> list[JobRun]:
        runs = [r for r in self._s.job_runs.values() if r.running]
        return sorted(runs, key=lambda r: (r.started_at, r.id or 0))


class MemoryAudit:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, entry: AuditEntry) -> AuditEntry:
        saved = replace(entry, id=len(self._s.audit) + 1)
        self._s.audit.append(saved)
        return saved

    def list_for(self, entity: str, entity_id: str) -> list[AuditEntry]:
        return [e for e in self._s.audit if (e.entity, e.entity_id) == (entity, entity_id)]

    def recent(self, *, limit: int = 100, entity: str | None = None) -> list[AuditEntry]:
        found = [e for e in self._s.audit if entity is None or e.entity == entity]
        return sorted(found, key=lambda e: (e.at, e.id or 0), reverse=True)[:limit]


def _archived_ok(archived_at: object, archived: bool | None) -> bool:
    return archived is None or (archived_at is not None) == archived


class MemoryOrganizations:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, org: Organization) -> None:
        if org.id in self._s.organizations:
            raise ValueError(f"중복 id: {org.id}")
        self._s.organizations[org.id] = org

    def update(self, org: Organization) -> None:
        if org.id not in self._s.organizations:
            raise LookupError(org.id)
        self._s.organizations[org.id] = org

    def delete(self, org_id: str) -> None:
        del self._s.organizations[org_id]

    def get(self, org_id: str) -> Organization | None:
        return self._s.organizations.get(org_id)

    def get_by_name(self, name: str) -> Organization | None:
        return next(
            (o for o in self._s.organizations.values() if o.name.lower() == name.lower()), None
        )

    def domain_owners(self, domains: Iterable[str]) -> dict[str, str]:
        wanted = set(domains)
        return {d: o.id for o in self._s.organizations.values() for d in o.domains if d in wanted}

    def find(self, *, archived: bool | None = False) -> list[Organization]:
        found = [o for o in self._s.organizations.values() if _archived_ok(o.archived_at, archived)]
        return sorted(found, key=lambda o: (o.name.lower(), o.id))


class MemoryProjects:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, project: Project) -> None:
        if project.id in self._s.projects:
            raise ValueError(f"중복 id: {project.id}")
        self._s.projects[project.id] = project

    def update(self, project: Project) -> None:
        if project.id not in self._s.projects:
            raise LookupError(project.id)
        self._s.projects[project.id] = project

    def delete(self, project_id: str) -> None:
        del self._s.projects[project_id]
        for key in [k for k in self._s.members if k[0] == project_id]:  # DB 의 ON DELETE CASCADE
            del self._s.members[key]
        self._s.traits = [t for t in self._s.traits if t.project_id != project_id]

    def get(self, project_id: str) -> Project | None:
        return self._s.projects.get(project_id)

    def get_by_code(self, code: str) -> Project | None:
        return next((p for p in self._s.projects.values() if p.code.lower() == code.lower()), None)

    def find(
        self,
        *,
        archived: bool | None = False,
        status: ProjectStatus | None = None,
        org_id: str | None = None,
    ) -> list[Project]:
        found = [
            p
            for p in self._s.projects.values()
            if _archived_ok(p.archived_at, archived)
            and (status is None or p.status == status)
            and (org_id is None or p.org_id == org_id)
        ]
        return sorted(found, key=lambda p: (p.sort_order, p.created_at, p.id))

    def count_by_org(self, org_id: str) -> int:
        return sum(1 for p in self._s.projects.values() if p.org_id == org_id)

    def max_sort_order(self) -> int:
        return max((p.sort_order for p in self._s.projects.values()), default=0)

    def types(self) -> list[str]:
        return sorted({p.type for p in self._s.projects.values() if p.type})


class MemoryContacts:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, contact: Contact) -> None:
        if contact.id in self._s.contacts:
            raise ValueError(f"중복 id: {contact.id}")
        self._s.contacts[contact.id] = contact

    def update(self, contact: Contact) -> None:
        if contact.id not in self._s.contacts:
            raise LookupError(contact.id)
        self._s.contacts[contact.id] = contact

    def delete(self, contact_id: str) -> None:
        del self._s.contacts[contact_id]

    def get(self, contact_id: str) -> Contact | None:
        return self._s.contacts.get(contact_id)

    def get_by_email(self, email: str) -> Contact | None:
        owner = self.email_owners([email]).get(email.lower())
        return None if owner is None else self._s.contacts[owner]

    def email_owners(self, emails: Iterable[str]) -> dict[str, str]:
        wanted = {e.lower() for e in emails}
        return {e: c.id for c in self._s.contacts.values() for e in c.emails if e in wanted}

    def find(self, *, archived: bool | None = False, org_id: str | None = None) -> list[Contact]:
        found = [
            c
            for c in self._s.contacts.values()
            if _archived_ok(c.archived_at, archived) and (org_id is None or c.org_id == org_id)
        ]
        return sorted(found, key=lambda c: (c.name.lower(), c.id))

    def search(self, query: str, *, limit: int) -> list[Contact]:
        q = query.strip().lower()
        found = [c for c in self.find() if q in c.name.lower() or any(q in e for e in c.emails)]
        return found[:limit]

    def count_by_org(self, org_id: str) -> int:
        return sum(1 for c in self._s.contacts.values() if c.org_id == org_id)


class MemoryMembers:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def add(self, member: ProjectMember) -> None:
        key = (member.project_id, member.contact_id)
        if key in self._s.members:
            raise ValueError(f"중복 멤버: {key}")
        self._s.members[key] = member

    def update(self, member: ProjectMember) -> None:
        key = (member.project_id, member.contact_id)
        if key not in self._s.members:
            raise LookupError(key)
        self._s.members[key] = member

    def delete(self, project_id: str, contact_id: str) -> None:
        del self._s.members[(project_id, contact_id)]

    def get(self, project_id: str, contact_id: str) -> ProjectMember | None:
        return self._s.members.get((project_id, contact_id))

    def for_project(self, project_id: str) -> list[ProjectMember]:
        found = [m for m in self._s.members.values() if m.project_id == project_id]
        return sorted(found, key=lambda m: (m.added_at, m.contact_id))

    def for_contact(self, contact_id: str) -> list[ProjectMember]:
        found = [m for m in self._s.members.values() if m.contact_id == contact_id]
        return sorted(found, key=lambda m: (m.added_at, m.project_id))


class MemoryTraits:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def _find(self, project_id: str, kind: TraitKind, value: str) -> ProjectTrait | None:
        return next(
            (
                t
                for t in self._s.traits
                if (t.project_id, t.kind) == (project_id, kind) and t.value.lower() == value.lower()
            ),
            None,
        )

    def add(self, trait: ProjectTrait) -> None:
        if self._find(trait.project_id, trait.kind, trait.value) is not None:
            raise ValueError(f"중복 특성: {trait}")
        self._s.traits.append(trait)

    def delete(self, project_id: str, kind: TraitKind, value: str) -> None:
        found = self._find(project_id, kind, value)
        if found is None:
            raise LookupError(value)
        self._s.traits.remove(found)

    def for_project(self, project_id: str) -> list[ProjectTrait]:
        return [t for t in self._s.traits if t.project_id == project_id]


class MemoryProfile:
    def __init__(self, s: MemoryStore) -> None:
        self._s = s

    def get(self) -> Profile | None:
        return self._s.profile

    def save(self, profile: Profile) -> None:
        if profile.updated_at is None:
            raise ValueError("updated_at 없음")
        self._s.profile = profile


class MemoryUnitOfWork:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store
        self._work: MemoryStore | None = None

    def _bind(self, work: MemoryStore) -> None:
        self.meta = MemoryMeta(work)
        self.job_runs = MemoryJobRuns(work)
        self.audit = MemoryAudit(work)
        self.organizations = MemoryOrganizations(work)
        self.projects = MemoryProjects(work)
        self.contacts = MemoryContacts(work)
        self.members = MemoryMembers(work)
        self.traits = MemoryTraits(work)
        self.profile = MemoryProfile(work)

    def __enter__(self) -> Self:
        if self._work is not None:
            raise RuntimeError("UnitOfWork 는 중첩해서 열 수 없습니다")
        self._work = self._store.copy()
        self._bind(self._work)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._work = None

    def commit(self) -> None:
        if self._work is None:
            raise RuntimeError("UnitOfWork 가 열려 있지 않습니다")
        self._work.commits += 1
        self._store.__dict__.update(self._work.copy().__dict__)

    def rollback(self) -> None:
        self._work = self._store.copy()
        self._bind(self._work)


class MemoryUnitOfWorkFactory:
    """`UnitOfWorkFactory` 가짜. `store` 로 커밋된 상태를 직접 확인한다."""

    def __init__(self) -> None:
        self.store = MemoryStore()

    def __call__(self) -> MemoryUnitOfWork:
        return MemoryUnitOfWork(self.store)
