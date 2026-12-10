"""화면 표시용 변환 — 날짜 형식, 이력 diff 를 사람이 읽는 문장으로.

업무 규칙은 없다. 값을 어떻게 보여 줄지만 정한다.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from dpm.domain.audit import AuditAction, AuditEntry
from dpm.domain.mail_handling import HandlingStatus, MailHandling, ResolutionMethod
from dpm.domain.members import ProjectMember, ProjectRole
from dpm.domain.organizations import OrgKind
from dpm.domain.projects import Priority, ProjectStatus
from dpm.domain.todos import Todo, TodoOwner, TodoStatus
from dpm.domain.traits import ProjectTraits, TraitKind

EMPTY = "—"
LONG_TEXT = 80

MEMBER_ENTITY = ProjectMember.AUDIT_ENTITY
TRAITS_ENTITY = ProjectTraits.AUDIT_ENTITY
HANDLING_ENTITY = MailHandling.AUDIT_ENTITY
TODO_ENTITY = Todo.AUDIT_ENTITY
ENTITY_LABELS = {
    "project": "프로젝트",
    "organization": "조직",
    "contact": "담당자",
    MEMBER_ENTITY: "프로젝트 멤버",
    TRAITS_ENTITY: "프로젝트 특성",
    "profile": "내 프로필",
    HANDLING_ENTITY: "메일 처리",
    TODO_ENTITY: "할 일",
}
ENTITY_URLS = {
    "project": "/projects/{id}",
    "organization": "/organizations/{id}",
    "contact": "/contacts/{id}",
    MEMBER_ENTITY: "/projects/{id}",
    TRAITS_ENTITY: "/projects/{id}",
    "profile": "/profile",
    HANDLING_ENTITY: "/mails/{id}/thread",
    TODO_ENTITY: "/todos/{id}",
}

FIELD_LABELS: dict[str, dict[str, str]] = {
    TRAITS_ENTITY: {k.value: k.label for k in TraitKind},
    "project": {
        "code": "코드",
        "name": "이름",
        "org_id": "고객사",
        "type": "유형",
        "status": "상태",
        "priority": "중요도",
        "start_date": "시작일",
        "end_date": "종료일",
        "description": "설명",
        "notion_url": "Notion 링크",
        "archived_at": "보관",
    },
    "organization": {
        "name": "이름",
        "kind": "구분",
        "domains": "메일 도메인",
        "note": "메모",
        "archived_at": "보관",
    },
    "profile": {"name": "이름", "emails": "내 메일 주소", "signature": "서명"},
    HANDLING_ENTITY: {"status": "상태", "method": "완료 방법", "note": "메모"},
    TODO_ENTITY: {
        "title": "할 일",
        "owner": "담당",
        "status": "상태",
        "priority": "우선순위",
        "project_id": "프로젝트",
        "due": "기한",
        "note": "메모",
    },
    "contact": {
        "name": "이름",
        "emails": "이메일",
        "org_id": "소속",
        "title": "직책",
        "phone": "전화",
        "note": "메모",
        "archived_at": "보관",
    },
}

type _LabelEnum = (
    type[ProjectStatus]
    | type[Priority]
    | type[OrgKind]
    | type[HandlingStatus]
    | type[ResolutionMethod]
    | type[TodoStatus]
    | type[TodoOwner]
)
_ENUMS: dict[str, _LabelEnum] = {
    "status": ProjectStatus,
    "priority": Priority,
    "kind": OrgKind,
}
# 엔티티마다 같은 필드 이름이 다른 뜻일 때 (예: 메일 처리의 status)
_ENTITY_ENUMS: dict[str, dict[str, _LabelEnum]] = {
    HANDLING_ENTITY: {"status": HandlingStatus, "method": ResolutionMethod},
    TODO_ENTITY: {"status": TodoStatus, "owner": TodoOwner, "priority": Priority},
}


def local_dt(value: datetime | None) -> str:
    """UTC 시각 → 이 PC 의 현지 시각 문자열."""
    return EMPTY if value is None else value.astimezone().strftime("%Y-%m-%d %H:%M")


_ERROR_PREFIX = re.compile(r"^[A-Z]\w*(Error|Failed|Exception): ")


def job_error(text: str) -> str:
    """job_runs.error 의 'MailIngestFailed: …' 같은 예외 이름을 떼고 내용만."""
    return _ERROR_PREFIX.sub("", text, count=1) or text


def file_size(size: int) -> str:
    """바이트 → '12 KB'·'1.4 MB'."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def period(start: date | None, end: date | None) -> str:
    if start is None and end is None:
        return EMPTY
    return f"{start.isoformat() if start else ''} ~ {end.isoformat() if end else ''}".strip()


@dataclass(frozen=True, slots=True)
class Change:
    field: str
    old: str
    new: str


def changes(entry: AuditEntry, names: Mapping[str, str] | None = None) -> list[Change]:
    """diff → [Change]. 생성·삭제는 값이 있는 필드만, 보관·복원은 보여 줄 필요 없음.

    names: id → 표시 이름 (조직·담당자). 지워진 항목은 '(삭제된 …)' 으로 보인다.
    """
    if entry.action in (AuditAction.ARCHIVED, AuditAction.RESTORED):
        return []
    names = names or {}
    if entry.entity == MEMBER_ENTITY:
        return [_member_change(cid, pair, names) for cid, pair in entry.diff.items()]
    labels = FIELD_LABELS.get(entry.entity, {})
    result = []
    for name, pair in entry.diff.items():
        if name == "archived_at":
            continue
        old, new = pair
        result.append(
            Change(
                field=labels.get(name, name),
                old=_value(name, old, names, entry.entity),
                new=_value(name, new, names, entry.entity),
            )
        )
    return result


def _member_change(contact_id: str, pair: list[Any], names: Mapping[str, str]) -> Change:
    """멤버 이력: 필드 = 담당자 이름, 값 = 역할."""
    old, new = (_role_label(v) for v in pair)
    return Change(field=names.get(contact_id, "(삭제된 담당자)"), old=old, new=new)


def _role_label(value: Any) -> str:
    if value is None:
        return EMPTY
    try:
        return ProjectRole(value).label
    except ValueError:
        return str(value)


def action_label(action: str) -> str:
    try:
        return AuditAction(action).label
    except ValueError:
        return action


def entity_label(entity: str) -> str:
    return ENTITY_LABELS.get(entity, entity)


def entity_url(entity: str, entity_id: str) -> str | None:
    pattern = ENTITY_URLS.get(entity)
    return None if pattern is None else pattern.format(id=entity_id)


def _value(name: str, value: Any, org_names: Mapping[str, str], entity: str = "") -> str:
    if value is None or value == "" or value == []:
        return EMPTY
    if name == "org_id":
        return org_names.get(str(value), "(삭제된 조직)")
    if name == "project_id":
        return org_names.get(str(value), "(삭제된 프로젝트)")
    enum = _ENTITY_ENUMS.get(entity, _ENUMS).get(name)
    if enum is not None:
        try:
            return enum(value).label
        except ValueError:
            return str(value)
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    text = str(value)
    return text if len(text) <= LONG_TEXT else text[:LONG_TEXT] + "…"
