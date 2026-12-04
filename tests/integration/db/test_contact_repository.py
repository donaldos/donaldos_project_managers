"""담당자 Sql 리포지토리 + 서비스 — 실제 SQLite."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, text

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.domain.contacts import ContactDraft
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrganizationDraft
from dpm.services.contacts import ContactService
from dpm.services.organizations import OrganizationService
from tests.fakes.clock import FixedClock


@pytest.fixture
def svc(uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> ContactService:
    return ContactService(uow_factory, clock)


@pytest.fixture
def orgs(uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> OrganizationService:
    return OrganizationService(uow_factory, clock)


def test_왕복과_자동_연결(svc: ContactService, orgs: OrganizationService) -> None:
    org = orgs.create(OrganizationDraft(name="ACME", domains="acme.com"))
    created = svc.create(
        ContactDraft(name="홍길동", emails="b@acme.com a@acme.com", title="과장", phone="02-1")
    )

    loaded = svc.get(created.id)

    assert loaded == created
    assert loaded.emails == ("b@acme.com", "a@acme.com")  # 입력 순서 유지
    assert loaded.org_id == org.id
    assert svc.by_email("A@ACME.COM") == loaded


def test_이메일_수정은_차이만_반영(svc: ContactService, engine: Engine) -> None:
    contact = svc.create(ContactDraft(name="홍", emails="a@x.com b@x.com"))

    svc.update(contact.id, ContactDraft(name="홍", emails="c@x.com a@x.com"))

    assert svc.get(contact.id).emails == ("c@x.com", "a@x.com")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM contact_emails")).scalar() == 2


def test_주소_중복_검사(svc: ContactService) -> None:
    svc.create(ContactDraft(name="홍", emails="a@x.com"))

    with pytest.raises(InvalidInputError):
        svc.create(ContactDraft(name="김", emails="A@x.com"))


def test_검색_와일드카드는_글자_그대로(svc: ContactService) -> None:
    svc.create(ContactDraft(name="100% 담당", emails="a_b@x.com"))
    svc.create(ContactDraft(name="1000 담당", emails="axb@x.com"))

    assert [c.name for c in svc.search("100%")] == ["100% 담당"]
    assert [c.name for c in svc.search("a_b")] == ["100% 담당"]
    assert [c.name for c in svc.search("담당")] == ["100% 담당", "1000 담당"]


def test_삭제하면_주소도_지워진다(svc: ContactService, engine: Engine) -> None:
    contact = svc.create(ContactDraft(name="홍", emails="a@x.com"))
    svc.archive(contact.id)

    svc.delete(contact.id, confirm="홍")

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM contact_emails")).scalar() == 0


def test_조직별_목록(svc: ContactService, orgs: OrganizationService) -> None:
    org = orgs.create(OrganizationDraft(name="ACME"))
    svc.create(ContactDraft(name="나", org_id=org.id))
    svc.create(ContactDraft(name="다른 사람"))

    assert [c.name for c in svc.find(org_id=org.id)] == ["나"]
    assert len(svc.find()) == 2
