"""리포지토리 포트. 구현은 domain 객체를 주고받고, 저장 기술(ORM 행)을 밖으로 내보내지 않는다.

공통 규칙 (엔티티 CRUD 리포지토리)
- `add` 는 새 레코드, `update` 는 id 로 찾아 전체 값을 덮어쓴다 (없으면 LookupError)
- `delete` 는 실제 삭제 — 보관(soft delete)은 엔티티 상태로 표현하고 `update` 로 저장한다
- 목록의 `archived` 인자: False = 사용 중만, True = 보관된 것만, None = 전부
"""

from collections.abc import Iterable
from typing import Protocol

from dpm.domain.audit import AuditEntry
from dpm.domain.contacts import Contact
from dpm.domain.jobs import JobRun
from dpm.domain.members import ProjectMember
from dpm.domain.organizations import Organization
from dpm.domain.profile import Profile
from dpm.domain.projects import Project, ProjectStatus
from dpm.domain.traits import ProjectTrait, TraitKind


class AppMetaRepository(Protocol):
    """앱 내부 키-값 (예: 마지막 백업 시각)."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...


class JobRunRepository(Protocol):
    def add(self, run: JobRun) -> JobRun:
        """저장하고 id 가 채워진 JobRun 을 돌려준다."""
        ...

    def update(self, run: JobRun) -> None:
        """id 로 찾아 상태를 갱신한다. 없으면 LookupError."""
        ...

    def get(self, run_id: int) -> JobRun | None: ...

    def recent(self, *, limit: int = 50, job: str | None = None) -> list[JobRun]:
        """최근 시작 순."""
        ...

    def last_ok(self, job: str) -> JobRun | None:
        """이 작업의 마지막 성공 실행."""
        ...

    def running(self) -> list[JobRun]:
        """아직 끝나지 않은 실행 (오래된 순)."""
        ...


class AuditLogRepository(Protocol):
    def add(self, entry: AuditEntry) -> AuditEntry: ...

    def list_for(self, entity: str, entity_id: str) -> list[AuditEntry]:
        """오래된 순."""
        ...

    def recent(self, *, limit: int = 100, entity: str | None = None) -> list[AuditEntry]:
        """최근 순."""
        ...


class OrganizationRepository(Protocol):
    def add(self, org: Organization) -> None: ...

    def update(self, org: Organization) -> None: ...

    def delete(self, org_id: str) -> None: ...

    def get(self, org_id: str) -> Organization | None: ...

    def get_by_name(self, name: str) -> Organization | None:
        """대소문자 구분 없이 찾는다."""
        ...

    def domain_owners(self, domains: Iterable[str]) -> dict[str, str]:
        """주어진 도메인 중 이미 등록된 것: {도메인: 조직 id}."""
        ...

    def find(self, *, archived: bool | None = False) -> list[Organization]:
        """이름 순."""
        ...


class ProjectRepository(Protocol):
    def add(self, project: Project) -> None: ...

    def update(self, project: Project) -> None: ...

    def delete(self, project_id: str) -> None: ...

    def get(self, project_id: str) -> Project | None: ...

    def get_by_code(self, code: str) -> Project | None:
        """대소문자 구분 없이 찾는다."""
        ...

    def find(
        self,
        *,
        archived: bool | None = False,
        status: ProjectStatus | None = None,
        org_id: str | None = None,
    ) -> list[Project]:
        """화면 정렬 순서(sort_order) 순."""
        ...

    def count_by_org(self, org_id: str) -> int:
        """보관된 것을 포함해 이 조직을 고객사로 쓰는 프로젝트 수."""
        ...

    def max_sort_order(self) -> int:
        """프로젝트가 없으면 0."""
        ...

    def types(self) -> list[str]:
        """지금까지 쓴 유형 값 (자동완성용, 가나다순)."""
        ...


class ContactRepository(Protocol):
    def add(self, contact: Contact) -> None: ...

    def update(self, contact: Contact) -> None: ...

    def delete(self, contact_id: str) -> None: ...

    def get(self, contact_id: str) -> Contact | None: ...

    def get_by_email(self, email: str) -> Contact | None:
        """정규화(소문자)된 주소로 찾는다. 보관된 담당자도 찾는다."""
        ...

    def email_owners(self, emails: Iterable[str]) -> dict[str, str]:
        """주어진 주소 중 이미 등록된 것: {주소: 담당자 id}."""
        ...

    def find(self, *, archived: bool | None = False, org_id: str | None = None) -> list[Contact]:
        """이름 순."""
        ...

    def search(self, query: str, *, limit: int) -> list[Contact]:
        """이름·이메일에 query 가 들어간 사용 중 담당자 (대소문자 무시, 이름 순)."""
        ...

    def count_by_org(self, org_id: str) -> int:
        """보관된 것을 포함해 이 조직에 속한 담당자 수."""
        ...


class ProfileRepository(Protocol):
    """내 프로필 (한 건)."""

    def get(self) -> Profile | None:
        """저장한 적이 없으면 None."""
        ...

    def save(self, profile: Profile) -> None: ...


class ProjectMemberRepository(Protocol):
    """키는 (project_id, contact_id). 프로젝트를 지우면 멤버도 함께 지워진다."""

    def add(self, member: ProjectMember) -> None: ...

    def update(self, member: ProjectMember) -> None:
        """역할 변경. 없으면 LookupError."""
        ...

    def delete(self, project_id: str, contact_id: str) -> None: ...

    def get(self, project_id: str, contact_id: str) -> ProjectMember | None: ...

    def for_project(self, project_id: str) -> list[ProjectMember]:
        """추가한 순."""
        ...

    def for_contact(self, contact_id: str) -> list[ProjectMember]:
        """추가한 순."""
        ...


class ProjectTraitRepository(Protocol):
    """키는 (project_id, kind, value) — value 는 대소문자 무시. 프로젝트를 지우면 함께 지워진다."""

    def add(self, trait: ProjectTrait) -> None: ...

    def delete(self, project_id: str, kind: TraitKind, value: str) -> None:
        """value 는 대소문자 무시. 없으면 LookupError."""
        ...

    def for_project(self, project_id: str) -> list[ProjectTrait]:
        """추가한 순."""
        ...
