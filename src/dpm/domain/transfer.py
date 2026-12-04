"""내보내기·가져오기 — 파일에서 읽은 레코드와 가져오기 결과 (ADR 0007).

가져오기 규칙
- **추가만 한다.** 이미 있는 항목(같은 id, 또는 같은 이름·코드·이메일·도메인)은 건드리지 않고
  '이미 있음' 으로 보고한다. 이 앱의 데이터를 파일이 덮어쓰는 일은 없다 (수동 입력이 이긴다)
- 파일 전체를 한 트랜잭션으로 처리한다. 오류가 하나라도 있으면 아무것도 저장하지 않는다
- 레코드의 값은 화면 입력과 같은 Draft 검증을 거친다

레코드의 참조(소속 조직, 멤버 담당자)는 JSON 은 파일 안의 id, CSV 는 조직 이름으로 한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from dpm.domain.contacts import ContactDraft
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.profile import ProfileDraft
from dpm.domain.projects import ProjectDraft

FORMAT = "dpm-export"
FORMAT_VERSION = 1
MAX_TEXT_CHARS = 5_000_000
MAX_RECORDS = 20_000


@dataclass(frozen=True, slots=True, kw_only=True)
class OrgRecord:
    id: str | None = None
    draft: OrganizationDraft
    archived: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ContactRecord:
    """draft.org_id = 파일 안의 조직 id (JSON). CSV 는 org_name 을 쓴다."""

    id: str | None = None
    draft: ContactDraft
    org_name: str = ""
    archived: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class MemberRecord:
    contact_id: str  # 파일 안의 담당자 id
    role: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectRecord:
    """draft.org_id = 파일 안의 조직 id (JSON). CSV 는 org_name 을 쓴다."""

    id: str | None = None
    draft: ProjectDraft
    org_name: str = ""
    archived: bool = False
    members: tuple[MemberRecord, ...] = ()
    traits: tuple[tuple[str, str], ...] = ()  # (종류, 값)


@dataclass(frozen=True, slots=True, kw_only=True)
class Bundle:
    """파일 하나에서 읽은 내용. 순서대로 조직 → 담당자 → 프로젝트 → 프로필 을 가져온다."""

    source: str  # "json" | "contacts.csv" | "projects.csv"
    organizations: tuple[OrgRecord, ...] = ()
    contacts: tuple[ContactRecord, ...] = ()
    projects: tuple[ProjectRecord, ...] = ()
    profile: ProfileDraft | None = None

    @property
    def size(self) -> int:
        return len(self.organizations) + len(self.contacts) + len(self.projects)


class Outcome(StrEnum):
    CREATED = "created"
    EXISTING = "existing"

    @property
    def label(self) -> str:
        return "추가" if self is Outcome.CREATED else "이미 있음"


@dataclass(frozen=True, slots=True)
class ImportLine:
    entity: str  # 화면 표시용: 조직, 담당자, 프로젝트, 내 프로필
    name: str
    outcome: Outcome
    detail: str = ""


@dataclass(slots=True)
class ImportReport:
    source: str
    lines: list[ImportLine] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    applied: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def created(self) -> int:
        return sum(1 for line in self.lines if line.outcome is Outcome.CREATED)

    @property
    def existing(self) -> int:
        return sum(1 for line in self.lines if line.outcome is Outcome.EXISTING)

    def summary(self) -> dict[str, tuple[int, int]]:
        """종류별 (추가, 이미 있음) — 파일에 나온 순서대로."""
        result: dict[str, tuple[int, int]] = {}
        for line in self.lines:
            added, same = result.get(line.entity, (0, 0))
            if line.outcome is Outcome.CREATED:
                added += 1
            else:
                same += 1
            result[line.entity] = (added, same)
        return result
