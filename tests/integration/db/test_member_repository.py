"""프로젝트 멤버 Sql 리포지토리 — 실제 SQLite 의 키·외래 키 동작."""

from __future__ import annotations

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import ConflictError
from dpm.domain.contacts import ContactDraft
from dpm.domain.members import ProjectRole
from dpm.domain.projects import ProjectDraft
from dpm.services.audit import AuditService
from dpm.services.contacts import ContactService
from dpm.services.members import ProjectMemberService
from dpm.services.projects import ProjectService
from tests.fakes.clock import FixedClock


@pytest.fixture
def services(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> tuple[ProjectService, ContactService, ProjectMemberService]:
    return (
        ProjectService(uow_factory, clock),
        ContactService(uow_factory, clock),
        ProjectMemberService(uow_factory, clock),
    )


def test_추가·조회·역할_변경·제외(
    services: tuple[ProjectService, ContactService, ProjectMemberService],
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    clock: FixedClock,
) -> None:
    projects, contacts, members = services
    p = projects.create(ProjectDraft(code="P", name="n"))
    a = contacts.create(ContactDraft(name="가", emails="a@x.com"))
    b = contacts.create(ContactDraft(name="나", emails="b@x.com"))

    members.add(p.id, a.id, "customer")
    clock.advance(minutes=1)
    members.add(p.id, "b@x.com", "pm")
    members.change_role(p.id, a.id, "partner")

    assert [(m.contact_id, m.role) for m in members.of_project(p.id)] == [
        (b.id, ProjectRole.PM),
        (a.id, ProjectRole.PARTNER),
    ]
    assert [m.project_id for m in members.of_contact(a.id)] == [p.id]

    members.remove(p.id, a.id)
    assert [m.contact_id for m in members.of_project(p.id)] == [b.id]

    history = AuditService(uow_factory).history_of(p.id, ["project", "project_member"])
    assert [(e.entity, e.action) for e in history][-1] == ("project", "created")
    assert len([e for e in history if e.entity == "project_member"]) == 4


def test_프로젝트를_지우면_멤버도_지워지고_멤버인_담당자는_못_지운다(
    services: tuple[ProjectService, ContactService, ProjectMemberService],
) -> None:
    projects, contacts, members = services
    p = projects.create(ProjectDraft(code="P", name="n"))
    a = contacts.create(ContactDraft(name="가", emails="a@x.com"))
    members.add(p.id, a.id, "pm")
    contacts.archive(a.id)

    with pytest.raises(ConflictError):
        contacts.delete(a.id, confirm="가")

    projects.archive(p.id)
    projects.delete(p.id, confirm="P")
    assert members.of_contact(a.id) == []
    contacts.delete(a.id, confirm="가")
