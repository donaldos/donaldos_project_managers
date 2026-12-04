"""OrganizationService — 이름·도메인 유일성, 삭제 보호, 변경 이력."""

from __future__ import annotations

import itertools

import pytest

from dpm.core.errors import ConflictError
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


@pytest.fixture
def uow() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def svc(uow: MemoryUnitOfWorkFactory) -> OrganizationService:
    counter = itertools.count(1)
    return OrganizationService(uow, FixedClock(), ids=lambda: f"o{next(counter)}")


def test_생성과_이력(svc: OrganizationService, uow: MemoryUnitOfWorkFactory) -> None:
    org = svc.create(OrganizationDraft(name="ACME", domains="acme.com"))

    assert org.id == "o1"
    entry = uow.store.audit[0]
    assert (entry.entity, entry.action) == ("organization", "created")
    assert entry.diff["domains"] == [None, ["acme.com"]]


def test_이름은_대소문자_구분_없이_유일(svc: OrganizationService) -> None:
    svc.create(OrganizationDraft(name="ACME"))

    with pytest.raises(InvalidInputError) as info:
        svc.create(OrganizationDraft(name="acme"))
    assert "name" in info.value.errors


def test_도메인은_한_조직에만(svc: OrganizationService) -> None:
    svc.create(OrganizationDraft(name="ACME", domains="acme.com"))

    with pytest.raises(InvalidInputError) as info:
        svc.create(OrganizationDraft(name="Other", domains="other.com ACME.com"))
    assert "acme.com (ACME)" in info.value.errors["domains"]


def test_자기_도메인을_다시_저장하는_것은_괜찮다(svc: OrganizationService) -> None:
    org = svc.create(OrganizationDraft(name="ACME", domains="acme.com"))

    updated = svc.update(org.id, OrganizationDraft(name="ACME", domains="acme.com\nacme.kr"))

    assert updated.domains == ("acme.com", "acme.kr")


def test_프로젝트가_쓰는_조직은_삭제할_수_없다(
    svc: OrganizationService, uow: MemoryUnitOfWorkFactory
) -> None:
    org = svc.create(OrganizationDraft(name="ACME"))
    ProjectService(uow, FixedClock()).create(ProjectDraft(code="P", name="n", org_id=org.id))
    svc.archive(org.id)

    with pytest.raises(ConflictError, match="1개"):
        svc.delete(org.id, confirm="ACME")
    assert org.id in uow.store.organizations


def test_보관_후_이름_확인으로_삭제(svc: OrganizationService, uow: MemoryUnitOfWorkFactory) -> None:
    org = svc.create(OrganizationDraft(name="ACME"))
    svc.archive(org.id)

    svc.delete(org.id, confirm="ACME")

    assert uow.store.organizations == {}
    assert [e.action for e in uow.store.audit] == ["created", "archived", "deleted"]
