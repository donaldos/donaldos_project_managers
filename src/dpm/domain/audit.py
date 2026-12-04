"""변경 이력 — 모든 엔티티가 함께 쓰는 공통 규칙.

엔티티가 `Auditable`(이력 이름 + 이력에 남길 필드)을 갖추면, 서비스는
`dpm.services.audit.record_change` 한 줄로 생성·수정·보관·복원·삭제를 기록한다.

diff 형식은 `{필드: [이전, 이후]}` 로 통일한다.
- 생성: 모든 필드 `[None, 값]`
- 수정·보관·복원: 바뀐 필드만
- 삭제: 모든 필드 `[값, None]` — 레코드가 사라져도 이력에서 마지막 상태를 볼 수 있다
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Protocol

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None
type FieldDiff = dict[str, list[JsonValue]]


class AuditAction(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    ARCHIVED = "archived"
    RESTORED = "restored"
    DELETED = "deleted"

    @property
    def label(self) -> str:
        return _ACTION_LABELS[self]


_ACTION_LABELS = {
    AuditAction.CREATED: "생성",
    AuditAction.UPDATED: "수정",
    AuditAction.ARCHIVED: "보관",
    AuditAction.RESTORED: "복원",
    AuditAction.DELETED: "삭제",
}


class Auditable(Protocol):
    """변경 이력을 남기는 엔티티."""

    AUDIT_ENTITY: ClassVar[str]  # 예: "project" — audit_log.entity 값

    @property
    def id(self) -> str: ...

    def audit_fields(self) -> dict[str, JsonValue]:
        """이력에 남길 필드. JSON 으로 저장할 수 있는 값만 (날짜는 ISO 문자열)."""
        ...


def field_diff(
    before: Mapping[str, JsonValue] | None, after: Mapping[str, JsonValue] | None
) -> FieldDiff:
    """두 상태의 차이. 한쪽이 None 이면 다른 쪽의 모든 필드가 차이다."""
    old = before or {}
    new = after or {}
    keys = list(old) + [k for k in new if k not in old]
    return {k: [old.get(k), new.get(k)] for k in keys if old.get(k) != new.get(k)}


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """엔티티 하나에 대한 변경 한 건. `diff` 예: {"status": ["active", "closed"]}."""

    entity: str
    entity_id: str
    action: str
    at: datetime
    diff: Mapping[str, Any] = field(default_factory=dict)
    id: int | None = None
