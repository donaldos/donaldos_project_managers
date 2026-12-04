"""ProjectTraitService — 추가·제거, 중복·충돌·보관 규칙, 자동 도메인, 이력."""

from __future__ import annotations

import pytest

from dpm.core.errors import NotFoundError
from dpm.domain.contacts import ContactDraft
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.organizations import Organization, OrganizationDraft
from dpm.domain.projects import Project, ProjectDraft
from dpm.domain.traits import PER_KIND_MAX, TraitKind
from dpm.services.audit import AuditService
from dpm.services.contacts import ContactService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from dpm.services.traits import AutoDomain, ProjectTraitService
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
        self.traits = ProjectTraitService(self.uow, self.clock)
        self.audit = AuditService(self.uow)

    def project(self, code: str = "P-1", org: Organization | None = None) -> Project:
        return self.projects.create(ProjectDraft(code=code, name="n", org_id=org.id if org else ""))

    def org(self, name: str, kind: str, domains: str) -> Organization:
        return self.orgs.create(OrganizationDraft(name=name, kind=kind, domains=domains))


@pytest.fixture
def w() -> World:
    return World()


def test_추가_제거와_이력은_프로젝트_단위_한_건(w: World) -> None:
    p = w.project()

    w.traits.add(p.id, "keyword", "콜봇, AICC")
    w.traits.add(p.id, "subject", r"\[KEPCO\]")
    traits = w.traits.remove(p.id, "keyword", "aicc")

    assert traits.values(TraitKind.KEYWORD) == ["콜봇"]
    assert w.traits.of_project(p.id).values(TraitKind.SUBJECT) == [r"\[KEPCO\]"]
    history = w.audit.history(traits.AUDIT_ENTITY, p.id)
    assert [e.diff for e in history] == [
        {"keyword": [["콜봇", "AICC"], ["콜봇"]]},
        {"subject": [[], [r"\[KEPCO\]"]]},
        {"keyword": [[], ["콜봇", "AICC"]]},
    ]


def test_이미_있는_값은_건너뛰고_모두_있으면_오류(w: World) -> None:
    p = w.project()
    w.traits.add(p.id, "keyword", "콜봇")

    assert w.traits.add(p.id, "keyword", "콜봇, EPD").values(TraitKind.KEYWORD) == ["콜봇", "EPD"]
    with pytest.raises(InvalidInputError, match="이미 등록"):
        w.traits.add(p.id, "keyword", "EPD")


def test_키워드와_제외어는_겹칠_수_없다(w: World) -> None:
    p = w.project()
    w.traits.add(p.id, "keyword", "회의록")

    with pytest.raises(InvalidInputError) as exc:
        w.traits.add(p.id, "exclude", "회의록")
    assert "핵심 키워드에 이미" in exc.value.errors["value"]


def test_종류별_개수_제한(w: World) -> None:
    p = w.project()
    w.traits.add(p.id, "keyword", ",".join(f"단어{i}" for i in range(PER_KIND_MAX)))

    with pytest.raises(InvalidInputError, match="까지"):
        w.traits.add(p.id, "keyword", "하나더")


def test_보관된_프로젝트는_못_바꾸고_없는_값은_NotFound(w: World) -> None:
    p = w.project()
    w.traits.add(p.id, "folder", "INBOX/A")

    with pytest.raises(NotFoundError):
        w.traits.remove(p.id, "folder", "INBOX/B")
    w.projects.archive(p.id)
    with pytest.raises(InvalidStateError):
        w.traits.add(p.id, "keyword", "콜봇")
    with pytest.raises(NotFoundError):
        w.traits.add("없는 id", "keyword", "콜봇")


def test_실패하면_아무것도_저장되지_않는다(w: World) -> None:
    p = w.project()
    commits = w.uow.store.commits

    with pytest.raises(InvalidInputError):
        w.traits.add(p.id, "subject", "[깨진")
    assert w.uow.store.commits == commits
    assert w.traits.of_project(p.id).empty


def test_자동_도메인은_고객사와_멤버_소속_내부_조직과_직접_넣은_것은_뺀다(w: World) -> None:
    client = w.org("고객", "customer", "client.com, client.co.kr")
    partner = w.org("협력사", "partner", "partner.com")
    ours = w.org("우리", "internal", "us.com")
    p = w.project(org=client)
    w.contacts.create(ContactDraft(name="협력", emails="a@partner.com", org_id=partner.id))
    w.contacts.create(ContactDraft(name="나", emails="me@us.com", org_id=ours.id))
    w.members.add(p.id, "a@partner.com", "partner")
    w.members.add(p.id, "me@us.com", "pm")
    w.traits.add(p.id, "domain", "client.co.kr")

    assert w.traits.auto_domains(p.id) == [
        AutoDomain("client.com", "고객"),
        AutoDomain("partner.com", "협력사"),
    ]
