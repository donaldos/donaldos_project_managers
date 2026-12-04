"""프로젝트 멤버 — 프로젝트별 담당자와 역할.

- 한 프로젝트에서 담당자 한 명은 역할 하나 (PM 여러 명은 가능)
- 역할을 고르지 않으면 담당자 소속 조직의 구분으로 정한다 (내부→내부 담당, 고객사→고객 담당,
  협력사→협력사). 소속이 없거나 '기타'면 사람이 골라야 한다
- 변경 이력은 프로젝트 단위로 묶는다: entity="project_member", entity_id=프로젝트 id,
  diff 는 `{담당자 id: [이전 역할, 이후 역할]}` (추가는 [None, 역할], 제외는 [역할, None])
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrgKind


class ProjectRole(StrEnum):
    PM = "pm"
    INTERNAL = "internal"
    CUSTOMER = "customer"
    PARTNER = "partner"

    @property
    def label(self) -> str:
        return _ROLE_LABELS[self]


_ROLE_LABELS = {
    ProjectRole.PM: "PM",
    ProjectRole.INTERNAL: "내부 담당",
    ProjectRole.CUSTOMER: "고객 담당",
    ProjectRole.PARTNER: "협력사",
}

_ROLE_BY_ORG_KIND = {
    OrgKind.INTERNAL: ProjectRole.INTERNAL,
    OrgKind.CUSTOMER: ProjectRole.CUSTOMER,
    OrgKind.PARTNER: ProjectRole.PARTNER,
}


def default_role(org_kind: OrgKind | None) -> ProjectRole | None:
    """소속 조직 구분으로 정한 기본 역할. 정할 수 없으면 None."""
    return None if org_kind is None else _ROLE_BY_ORG_KIND.get(org_kind)


def parse_role(raw: str) -> ProjectRole | None:
    """폼 값 → 역할. 빈 값은 None(자동), 모르는 값은 InvalidInputError."""
    value = raw.strip()
    if not value:
        return None
    try:
        return ProjectRole(value)
    except ValueError:
        raise InvalidInputError({"role": "역할을 목록에서 고르세요"}) from None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectMember:
    AUDIT_ENTITY: ClassVar[str] = "project_member"

    project_id: str
    contact_id: str
    role: ProjectRole
    added_at: datetime

    @property
    def id(self) -> str:
        """이력은 프로젝트 단위로 묶는다 (Auditable)."""
        return self.project_id

    def with_role(self, role: ProjectRole) -> ProjectMember:
        return replace(self, role=role)

    def audit_fields(self) -> dict[str, JsonValue]:
        return {self.contact_id: self.role.value}
