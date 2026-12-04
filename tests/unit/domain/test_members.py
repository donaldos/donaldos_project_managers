"""프로젝트 멤버 domain — 역할 파싱·기본 역할·이력 필드."""

from __future__ import annotations

import pytest

from dpm.domain.audit import field_diff
from dpm.domain.errors import InvalidInputError
from dpm.domain.members import ProjectMember, ProjectRole, default_role, parse_role
from dpm.domain.organizations import OrgKind
from tests.fakes.clock import DEFAULT_NOW as NOW


@pytest.mark.parametrize(
    ("kind", "role"),
    [
        (OrgKind.INTERNAL, ProjectRole.INTERNAL),
        (OrgKind.CUSTOMER, ProjectRole.CUSTOMER),
        (OrgKind.PARTNER, ProjectRole.PARTNER),
        (OrgKind.OTHER, None),
        (None, None),
    ],
)
def test_소속_구분으로_기본_역할(kind: OrgKind | None, role: ProjectRole | None) -> None:
    assert default_role(kind) is role


def test_역할_파싱() -> None:
    assert parse_role(" pm ") is ProjectRole.PM
    assert parse_role("") is None
    with pytest.raises(InvalidInputError):
        parse_role("boss")


def test_이력은_프로젝트_id_로_묶고_담당자별_역할을_남긴다() -> None:
    member = ProjectMember(project_id="p1", contact_id="c1", role=ProjectRole.PM, added_at=NOW)
    changed = member.with_role(ProjectRole.CUSTOMER)

    assert member.id == "p1"
    assert ProjectMember.AUDIT_ENTITY == "project_member"
    assert field_diff(member.audit_fields(), changed.audit_fields()) == {"c1": ["pm", "customer"]}
    assert ProjectRole.INTERNAL.label == "내부 담당"
