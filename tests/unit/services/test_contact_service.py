"""ContactService — 이메일 유일성, 도메인 자동 연결, 메일 주소로 찾기, 검색, 이력."""

from __future__ import annotations

import itertools

import pytest

from dpm.core.errors import ConflictError
from dpm.domain.contacts import ContactDraft
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrganizationDraft
from dpm.services.contacts import ContactService
from dpm.services.organizations import OrganizationService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


@pytest.fixture
def uow() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def svc(uow: MemoryUnitOfWorkFactory) -> ContactService:
    counter = itertools.count(1)
    return ContactService(uow, FixedClock(), ids=lambda: f"c{next(counter)}")


@pytest.fixture
def orgs(uow: MemoryUnitOfWorkFactory) -> OrganizationService:
    counter = itertools.count(1)
    return OrganizationService(uow, FixedClock(), ids=lambda: f"o{next(counter)}")


def test_생성과_이력(svc: ContactService, uow: MemoryUnitOfWorkFactory) -> None:
    contact = svc.create(ContactDraft(name="홍길동", emails="Hong@x.com"))

    assert contact.id == "c1"
    entry = uow.store.audit[0]
    assert (entry.entity, entry.action) == ("contact", "created")
    assert entry.diff["emails"] == [None, ["hong@x.com"]]


def test_주소는_한_담당자에게만(svc: ContactService) -> None:
    svc.create(ContactDraft(name="홍길동", emails="hong@x.com"))

    with pytest.raises(InvalidInputError) as info:
        svc.create(ContactDraft(name="동명이인", emails="other@x.com HONG@x.com"))
    assert "hong@x.com (홍길동)" in info.value.errors["emails"]


def test_동명이인은_허용(svc: ContactService) -> None:
    svc.create(ContactDraft(name="홍길동", emails="a@x.com"))

    assert svc.create(ContactDraft(name="홍길동", emails="b@x.com")).name == "홍길동"


def test_등록할_때_도메인으로_소속을_자동_연결(
    svc: ContactService, orgs: OrganizationService
) -> None:
    acme = orgs.create(OrganizationDraft(name="ACME", domains="acme.com"))

    contact = svc.create(ContactDraft(name="홍길동", emails="gmail@gmail.com hong@ACME.com"))

    assert contact.org_id == acme.id


def test_사람이_고른_소속이_이긴다(svc: ContactService, orgs: OrganizationService) -> None:
    orgs.create(OrganizationDraft(name="ACME", domains="acme.com"))
    partner = orgs.create(OrganizationDraft(name="협력사", kind="partner"))

    contact = svc.create(ContactDraft(name="홍", emails="hong@acme.com", org_id=partner.id))

    assert contact.org_id == partner.id


def test_수정할_때는_자동_연결하지_않는다(svc: ContactService, orgs: OrganizationService) -> None:
    orgs.create(OrganizationDraft(name="ACME", domains="acme.com"))
    contact = svc.create(ContactDraft(name="홍", emails="hong@acme.com"))

    cleared = svc.update(contact.id, ContactDraft(name="홍", emails="hong@acme.com", org_id=""))

    assert cleared.org_id is None


def test_도메인이_여러_조직이거나_보관된_조직이면_자동_연결하지_않는다(
    svc: ContactService, orgs: OrganizationService
) -> None:
    orgs.create(OrganizationDraft(name="A", domains="a.com"))
    orgs.create(OrganizationDraft(name="B", domains="b.com"))
    archived = orgs.create(OrganizationDraft(name="C", domains="c.com"))
    orgs.archive(archived.id)

    assert svc.create(ContactDraft(name="1", emails="x@a.com y@b.com")).org_id is None
    assert svc.create(ContactDraft(name="2", emails="z@c.com")).org_id is None


def test_메일_주소로_담당자와_조직을_찾는다(svc: ContactService, orgs: OrganizationService) -> None:
    acme = orgs.create(OrganizationDraft(name="ACME", domains="acme.com"))
    contact = svc.create(ContactDraft(name="홍길동", emails="hong@acme.com"))

    assert svc.by_email("<HONG@Acme.com>") == contact
    assert svc.by_email("nobody@acme.com") is None
    assert svc.by_email("형식 아님") is None
    found = svc.organization_for("nobody@ACME.com")
    assert found is not None and found.id == acme.id
    assert svc.organization_for("x@unknown.com") is None


def test_검색은_이름·이메일_대소문자_무시_사용_중만(svc: ContactService) -> None:
    a = svc.create(ContactDraft(name="홍길동", emails="hong@acme.com"))
    svc.create(ContactDraft(name="Kim Acme", emails="kim@x.com"))
    gone = svc.create(ContactDraft(name="보관된 ACME 사람"))
    svc.archive(gone.id)

    assert [c.name for c in svc.search("ACME")] == ["Kim Acme", "홍길동"]
    assert [c.id for c in svc.search("길동")] == [a.id]
    assert svc.search("  ") == []
    assert len(svc.search("m", limit=1)) == 1


def test_보관·삭제(svc: ContactService, uow: MemoryUnitOfWorkFactory) -> None:
    contact = svc.create(ContactDraft(name="홍길동", emails="hong@x.com"))
    svc.archive(contact.id)

    svc.delete(contact.id, confirm="홍길동")

    assert uow.store.contacts == {}
    assert [e.action for e in uow.store.audit] == ["created", "archived", "deleted"]
    # 지운 담당자의 주소는 다시 쓸 수 있다
    assert svc.create(ContactDraft(name="새 사람", emails="hong@x.com")).emails == ("hong@x.com",)


def test_담당자가_속한_조직은_삭제할_수_없다(
    svc: ContactService, orgs: OrganizationService
) -> None:
    org = orgs.create(OrganizationDraft(name="ACME"))
    svc.create(ContactDraft(name="홍", org_id=org.id))
    orgs.archive(org.id)

    with pytest.raises(ConflictError, match="담당자 1명"):
        orgs.delete(org.id, confirm="ACME")
