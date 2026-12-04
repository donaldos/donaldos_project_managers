"""프로젝트.

내부 ID(UUID)와 표시 코드(`code`)를 분리한다 — 다른 데이터는 모두 ID 로 연결하므로 코드를 바꿔도
연결이 깨지지 않는다. 코드는 대소문자를 구분하지 않고 유일하다(저장소가 보장).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import ClassVar
from urllib.parse import urlsplit

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError, InvalidStateError

CODE_MAX = 50
NAME_MAX = 200
TYPE_MAX = 50
DESCRIPTION_MAX = 10000
URL_MAX = 500
# Notion 페이지 주소로 인정하는 호스트 (하위 도메인 포함 — 예: 회사.notion.site)
NOTION_HOSTS = ("notion.so", "notion.site", "notion.com")

_CODE_RE = re.compile(r"^\w[\w.-]*$")  # 한글·영숫자·밑줄로 시작, 이후 . - 허용, 공백 없음


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    WAITING = "waiting"
    MAINTENANCE = "maintenance"
    CLOSED = "closed"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]


_STATUS_LABELS = {
    ProjectStatus.ACTIVE: "진행",
    ProjectStatus.WAITING: "대기",
    ProjectStatus.MAINTENANCE: "유지보수",
    ProjectStatus.CLOSED: "종료",
}


class Priority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def label(self) -> str:
        return _PRIORITY_LABELS[self]


_PRIORITY_LABELS = {Priority.HIGH: "상", Priority.MEDIUM: "중", Priority.LOW: "하"}


@dataclass(frozen=True, slots=True)
class ProjectFields:
    """검증·정규화가 끝난 프로젝트 입력값. `org_id` 의 존재 여부는 서비스가 확인한다."""

    code: str
    name: str
    org_id: str | None = None
    type: str = ""
    status: ProjectStatus = ProjectStatus.ACTIVE
    priority: Priority = Priority.MEDIUM
    start_date: date | None = None
    end_date: date | None = None
    description: str = ""
    notion_url: str = ""


@dataclass(frozen=True, slots=True)
class ProjectDraft:
    """사용자가 입력한 그대로의 값 (폼·가져오기). 날짜는 'YYYY-MM-DD', 빈 문자열은 '없음'."""

    code: str = ""
    name: str = ""
    org_id: str = ""
    type: str = ""
    status: str = ProjectStatus.ACTIVE.value
    priority: str = Priority.MEDIUM.value
    start_date: str = ""
    end_date: str = ""
    description: str = ""
    notion_url: str = ""

    @classmethod
    def of(cls, project: Project) -> ProjectDraft:
        """수정 폼의 초기값."""
        return cls(
            code=project.code,
            name=project.name,
            org_id=project.org_id or "",
            type=project.type,
            status=project.status.value,
            priority=project.priority.value,
            start_date=_iso_date(project.start_date) or "",
            end_date=_iso_date(project.end_date) or "",
            description=project.description,
            notion_url=project.notion_url,
        )

    def validate(self) -> ProjectFields:
        errors: dict[str, str] = {}

        code = self.code.strip()
        if not code:
            errors["code"] = "코드를 입력하세요"
        elif len(code) > CODE_MAX:
            errors["code"] = f"코드는 {CODE_MAX}자 이하로 입력하세요"
        elif not _CODE_RE.fullmatch(code):
            errors["code"] = "코드는 공백 없이 글자·숫자·밑줄(_)·점(.)·하이픈(-)만 쓸 수 있습니다"

        name = " ".join(self.name.split())
        if not name:
            errors["name"] = "이름을 입력하세요"
        elif len(name) > NAME_MAX:
            errors["name"] = f"이름은 {NAME_MAX}자 이하로 입력하세요"

        kind = " ".join(self.type.split())
        if len(kind) > TYPE_MAX:
            errors["type"] = f"유형은 {TYPE_MAX}자 이하로 입력하세요"

        status = _enum(ProjectStatus, self.status, "status", "상태", errors, ProjectStatus.ACTIVE)
        priority = _enum(Priority, self.priority, "priority", "중요도", errors, Priority.MEDIUM)

        start = _parse_date(self.start_date, "start_date", errors)
        end = _parse_date(self.end_date, "end_date", errors)
        if start and end and end < start:
            errors["end_date"] = "종료일이 시작일보다 앞설 수 없습니다"

        description = self.description.strip()
        if len(description) > DESCRIPTION_MAX:
            errors["description"] = f"설명은 {DESCRIPTION_MAX}자 이하로 입력하세요"

        try:
            notion_url = normalize_notion_url(self.notion_url)
        except ValueError as exc:
            errors["notion_url"] = str(exc)
            notion_url = ""

        if errors:
            raise InvalidInputError(errors)
        return ProjectFields(
            code=code,
            name=name,
            org_id=self.org_id.strip() or None,
            type=kind,
            status=status,
            priority=priority,
            start_date=start,
            end_date=end,
            description=description,
            notion_url=notion_url,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Project:
    AUDIT_ENTITY: ClassVar[str] = "project"

    id: str
    code: str
    name: str
    org_id: str | None = None
    type: str = ""
    status: ProjectStatus = ProjectStatus.ACTIVE
    priority: Priority = Priority.MEDIUM
    start_date: date | None = None
    end_date: date | None = None
    description: str = ""
    notion_url: str = ""
    sort_order: int = 0
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, *, id: str, fields: ProjectFields, sort_order: int, now: datetime) -> Project:
        draft = cls(id=id, code="", name="", created_at=now, updated_at=now)
        return replace(draft.edit(fields, now=now), sort_order=sort_order)

    @property
    def archived(self) -> bool:
        return self.archived_at is not None

    def edit(self, fields: ProjectFields, *, now: datetime) -> Project:
        return replace(
            self,
            code=fields.code,
            name=fields.name,
            org_id=fields.org_id,
            type=fields.type,
            status=fields.status,
            priority=fields.priority,
            start_date=fields.start_date,
            end_date=fields.end_date,
            description=fields.description,
            notion_url=fields.notion_url,
            updated_at=now,
        )

    def archive(self, *, now: datetime) -> Project:
        if self.archived:
            raise InvalidStateError(f"이미 보관된 프로젝트입니다: {self.code}")
        return replace(self, archived_at=now, updated_at=now)

    def restore(self, *, now: datetime) -> Project:
        if not self.archived:
            raise InvalidStateError(f"보관된 프로젝트가 아닙니다: {self.code}")
        return replace(self, archived_at=None, updated_at=now)

    def check_deletable(self, confirm: str) -> None:
        """완전 삭제 조건: 보관된 상태 + 확인 입력이 코드와 같음."""
        if not self.archived:
            raise InvalidStateError("보관한 프로젝트만 완전히 삭제할 수 있습니다. 먼저 보관하세요.")
        if confirm.strip() != self.code:
            raise InvalidInputError({"confirm": "확인을 위해 프로젝트 코드를 정확히 입력하세요"})

    def audit_fields(self) -> dict[str, JsonValue]:
        """정렬 순서(sort_order)는 화면 배치일 뿐이라 이력에 남기지 않는다."""
        return {
            "code": self.code,
            "name": self.name,
            "org_id": self.org_id,
            "type": self.type,
            "status": self.status.value,
            "priority": self.priority.value,
            "start_date": _iso_date(self.start_date),
            "end_date": _iso_date(self.end_date),
            "description": self.description,
            "notion_url": self.notion_url,
            "archived_at": None if self.archived_at is None else self.archived_at.isoformat(),
        }


def normalize_notion_url(raw: str) -> str:
    """Notion 페이지 주소 확인. 빈 값은 '없음'. 'www.notion.so/…' 처럼 https:// 를 빼도 붙여 준다.

    화면에서 링크(href)로 쓰므로 https 이면서 Notion 주소인 것만 받는다
    (javascript: 등 다른 스킴이나 엉뚱한 사이트가 링크로 들어가지 않게). 틀리면 ValueError.
    """
    value = raw.strip()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    if len(value) > URL_MAX:
        raise ValueError(f"주소는 {URL_MAX}자 이하여야 합니다")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in value):
        raise ValueError("주소에 공백이 들어갈 수 없습니다")
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    is_notion = any(host == h or host.endswith("." + h) for h in NOTION_HOSTS)
    if parts.scheme.lower() != "https" or not is_notion:
        raise ValueError(
            "Notion 페이지 주소를 붙여 넣으세요 (https://www.notion.so/… 또는 …notion.site/…)"
        )
    return value


def _iso_date(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse_date(raw: str, name: str, errors: dict[str, str]) -> date | None:
    value = raw.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        errors[name] = "날짜는 YYYY-MM-DD 형식으로 입력하세요"
        return None


def _enum[E: StrEnum](
    enum: type[E], raw: str, name: str, label: str, errors: dict[str, str], default: E
) -> E:
    try:
        return enum(raw.strip())
    except ValueError:
        errors[name] = f"{label}를 목록에서 고르세요"
        return default
