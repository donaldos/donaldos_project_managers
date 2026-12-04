"""ProjectMemberService — 담당자 지정 방식, 기본 역할, 보관 규칙, 이력."""

from __future__ import annotations

import pytest

from dpm.core.errors import ConflictError, NotFoundError
from dpm.domain.contacts import Contact, ContactDraft
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.members import ProjectRole
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import Project, ProjectDraft
from dpm.services.contacts import ContactService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


class World:
    def __init__(self) -> None:
        self.uow = MemoryUnitOfWorkFactory()
        self.clock = FixedClock()
        self.projects = ProjectService(self.uow, self.clock)
        self.orgs = OrganizationService(self.uow, self.clock)
        self.contacts = ContactService(self.uow, self.clock)
        self.members = ProjectMemberService(self.uow, self.clock)

    def project(self, code: str = "P-1") -> Project:
        return self.projects.create(ProjectDraft(code=code, name="n"))

    def contact(self, name: str, emails: str = "", org: str = "") -> Contact:
        return self.contacts.create(ContactDraft(name=name, emails=emails, org_id=org))


@pytest.fixture
def w() -> World:
    world = World()
    world.orgs.create(OrganizationDraft(name="우리회사", kind="internal", domains="us.com"))
    world.orgs.create(OrganizationDraft(name="고객", kind="customer", domains="client.com"))
    world.orgs.create(OrganizationDraft(name="기타", kind="other", domains="etc.com"))
    return world


def test_소속으로_역할이_정해진다(w: World) -> None:
    p = w.project()
    w.contact("나", "me@us.com")
    w.contact("고객님", "kim@client.com")

    assert w.members.add(p.id, "me@us.com").role is ProjectRole.INTERNAL
    assert w.members.add(p.id, "KIM@client.com").role is ProjectRole.CUSTOMER


def test_고른_역할이_이긴다(w: World) -> None:
    p = w.project()
    w.contact("나", "me@us.com")

    assert w.members.add(p.id, "me@us.com", "pm").role is ProjectRole.PM


def test_소속으로_정할_수_없으면_역할을_골라야(w: World) -> None:
    p = w.project()
    w.contact("기타 사람", "x@etc.com")
    w.contact("무소속")

    for ref in ("x@etc.com", "무소속"):
        with pytest.raises(InvalidInputError) as info:
            w.members.add(p.id, ref)
        assert "role" in info.value.errors
    assert w.members.add(p.id, "무소속", "partner").role is ProjectRole.PARTNER


def test_담당자는_id·이메일·이름으로_지정(w: World) -> None:
    p = w.project()
    by_id = w.contact("가", "a@us.com")
    w.contact("나", "b@us.com")
    w.contact("다", "c@us.com")

    w.members.add(p.id, by_id.id)
    w.members.add(p.id, "B@US.COM")
    w.members.add(p.id, " 다 ")

    assert len(w.members.of_project(p.id)) == 3


@pytest.mark.parametrize(
    ("ref", "message"),
    [("", "입력하세요"), ("없는사람", "등록된 담당자가 아닙니다"), ("동명", "2명입니다")],
)
def test_담당자를_찾을_수_없거나_모호하면(w: World, ref: str, message: str) -> None:
    p = w.project()
    w.contact("동명", "d1@us.com")
    w.contact("동명", "d2@us.com")

    with pytest.raises(InvalidInputError, match=message):
        w.members.add(p.id, ref)


def test_중복_추가와_보관된_담당자(w: World) -> None:
    p = w.project()
    me = w.contact("나", "me@us.com")
    gone = w.contact("퇴사", "old@us.com")
    w.contacts.archive(gone.id)
    w.members.add(p.id, me.id)

    with pytest.raises(InvalidInputError, match="이미 멤버"):
        w.members.add(p.id, me.id)
    with pytest.raises(InvalidInputError, match="보관된 담당자"):
        w.members.add(p.id, "old@us.com")


def test_정렬은_역할_순(w: World) -> None:
    p = w.project()
    w.contact("고객님", "kim@client.com")
    w.contact("나", "me@us.com")
    w.members.add(p.id, "kim@client.com")
    w.members.add(p.id, "me@us.com", "pm")

    assert [m.role for m in w.members.of_project(p.id)] == [ProjectRole.PM, ProjectRole.CUSTOMER]


def test_역할_변경과_제외_이력(w: World) -> None:
    p = w.project()
    me = w.contact("나", "me@us.com")
    w.members.add(p.id, me.id)

    w.members.change_role(p.id, me.id, "pm")
    w.members.change_role(p.id, me.id, "pm")  # 같은 역할 — 기록 안 함
    w.members.remove(p.id, me.id)

    entries = [e for e in w.uow.store.audit if e.entity == "project_member"]
    assert [(e.entity_id, e.action, e.diff) for e in entries] == [
        (p.id, "created", {me.id: [None, "internal"]}),
        (p.id, "updated", {me.id: ["internal", "pm"]}),
        (p.id, "deleted", {me.id: ["pm", None]}),
    ]
    assert w.members.of_project(p.id) == []
    with pytest.raises(NotFoundError):
        w.members.remove(p.id, me.id)
    with pytest.raises(InvalidInputError):
        w.members.change_role(p.id, me.id, "")


def test_보관된_프로젝트의_멤버는_바꿀_수_없다(w: World) -> None:
    p = w.project()
    me = w.contact("나", "me@us.com")
    w.members.add(p.id, me.id)
    w.projects.archive(p.id)

    with pytest.raises(InvalidStateError):
        w.members.add(p.id, me.id)
    with pytest.raises(InvalidStateError):
        w.members.remove(p.id, me.id)
    with pytest.raises(NotFoundError):
        w.members.add("없는 프로젝트", me.id)


def test_멤버인_담당자는_삭제할_수_없고_프로젝트를_지우면_멤버도_지워진다(w: World) -> None:
    p = w.project()
    me = w.contact("나", "me@us.com")
    w.members.add(p.id, me.id)
    w.contacts.archive(me.id)

    with pytest.raises(ConflictError, match="프로젝트 1개"):
        w.contacts.delete(me.id, confirm="나")

    w.projects.archive(p.id)
    w.projects.delete(p.id, confirm="P-1")
    assert w.members.of_contact(me.id) == []
    w.contacts.delete(me.id, confirm="나")
