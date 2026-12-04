"""ProjectService — 메모리 UoW 로 규칙과 변경 이력 기록을 확인한다."""

from __future__ import annotations

import itertools
from collections.abc import Callable

import pytest

from dpm.core.errors import NotFoundError
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft, ProjectStatus
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


@pytest.fixture
def uow() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


def _ids(prefix: str) -> Callable[[], str]:
    counter = itertools.count(1)
    return lambda: f"{prefix}{next(counter)}"


@pytest.fixture
def svc(uow: MemoryUnitOfWorkFactory, clock: FixedClock) -> ProjectService:
    return ProjectService(uow, clock, ids=_ids("p"))


@pytest.fixture
def orgs(uow: MemoryUnitOfWorkFactory, clock: FixedClock) -> OrganizationService:
    return OrganizationService(uow, clock, ids=_ids("o"))


def draft(code: str = "P-1", **kw: str) -> ProjectDraft:
    return ProjectDraft(code=code, name=kw.pop("name", f"{code} 이름"), **kw)


def actions(uow: MemoryUnitOfWorkFactory) -> list[tuple[str, str]]:
    return [(e.entity_id, e.action) for e in uow.store.audit]


# ---------------------------------------------------------------- 생성·수정


def test_생성하면_UUID_와_순서를_주고_이력을_남긴다(
    svc: ProjectService, uow: MemoryUnitOfWorkFactory, clock: FixedClock
) -> None:
    first = svc.create(draft("P-1"))
    second = svc.create(draft("P-2"))

    assert (first.id, first.sort_order, second.sort_order) == ("p1", 1, 2)
    assert first.created_at == clock.now()
    entry = uow.store.audit[0]
    assert (entry.entity, entry.entity_id, entry.action) == ("project", "p1", "created")
    assert entry.diff["code"] == [None, "P-1"]
    assert entry.at == clock.now()


def test_코드는_대소문자_구분_없이_유일(svc: ProjectService) -> None:
    svc.create(draft("P-1"))

    with pytest.raises(InvalidInputError) as info:
        svc.create(draft("p-1"))
    assert "code" in info.value.errors


def test_검증에_실패하면_아무것도_저장하지_않는다(
    svc: ProjectService, uow: MemoryUnitOfWorkFactory
) -> None:
    with pytest.raises(InvalidInputError):
        svc.create(draft("", name=""))

    assert uow.store.projects == {}
    assert uow.store.audit == []


def test_수정은_바뀐_필드만_이력에(
    svc: ProjectService, uow: MemoryUnitOfWorkFactory, clock: FixedClock
) -> None:
    project = svc.create(draft("P-1"))
    clock.advance(hours=1)

    updated = svc.update(project.id, draft("P-1", name="새 이름", status="closed"))

    assert updated.status is ProjectStatus.CLOSED
    assert updated.updated_at == clock.now()
    assert updated.created_at == project.created_at
    assert uow.store.audit[-1].diff == {
        "name": ["P-1 이름", "새 이름"],
        "status": ["active", "closed"],
    }


def test_바뀐_것이_없는_수정은_기록하지_않는다(
    svc: ProjectService, uow: MemoryUnitOfWorkFactory
) -> None:
    project = svc.create(draft("P-1"))

    same = svc.update(project.id, ProjectDraft.of(project))

    assert same == project
    assert actions(uow) == [("p1", "created")]


def test_코드를_바꿔도_ID는_그대로(svc: ProjectService) -> None:
    project = svc.create(draft("P-1"))

    renamed = svc.update(project.id, draft("NEW-1"))

    assert renamed.id == project.id
    assert svc.get(project.id).code == "NEW-1"


def test_자기_코드는_중복이_아니다(svc: ProjectService) -> None:
    project = svc.create(draft("P-1"))

    assert svc.update(project.id, draft("p-1")).code == "p-1"  # 대소문자만 바꾸기


def test_없는_프로젝트(svc: ProjectService) -> None:
    with pytest.raises(NotFoundError):
        svc.get("nope")
    with pytest.raises(NotFoundError):
        svc.update("nope", draft())


# ---------------------------------------------------------------- 고객사


def test_고객사는_있는_조직이어야(svc: ProjectService, orgs: OrganizationService) -> None:
    with pytest.raises(InvalidInputError) as info:
        svc.create(draft(org_id="nope"))
    assert "org_id" in info.value.errors

    org = orgs.create(OrganizationDraft(name="ACME"))
    assert svc.create(draft(org_id=org.id)).org_id == org.id


def test_보관된_조직은_새로_고를_수_없지만_이미_연결된_것은_유지(
    svc: ProjectService, orgs: OrganizationService
) -> None:
    org = orgs.create(OrganizationDraft(name="ACME"))
    project = svc.create(draft("P-1", org_id=org.id))
    orgs.archive(org.id)

    with pytest.raises(InvalidInputError):
        svc.create(draft("P-2", org_id=org.id))
    kept = svc.update(project.id, draft("P-1", org_id=org.id, name="이름만 수정"))
    assert kept.org_id == org.id


# ---------------------------------------------------------------- 보관·복원·삭제


def test_보관_복원_이력(svc: ProjectService, uow: MemoryUnitOfWorkFactory) -> None:
    project = svc.create(draft())

    svc.archive(project.id)
    assert svc.find() == []
    assert [p.id for p in svc.find(archived=True)] == [project.id]

    svc.restore(project.id)
    assert actions(uow) == [("p1", "created"), ("p1", "archived"), ("p1", "restored")]
    assert list(uow.store.audit[1].diff) == ["archived_at"]


def test_복원하면_목록_맨_뒤로(svc: ProjectService) -> None:
    a = svc.create(draft("A"))
    svc.create(draft("B"))
    svc.archive(a.id)

    svc.restore(a.id)

    assert [p.code for p in svc.find()] == ["B", "A"]


def test_완전_삭제는_보관된_것만_코드_확인_후(
    svc: ProjectService, uow: MemoryUnitOfWorkFactory
) -> None:
    project = svc.create(draft("P-1"))
    with pytest.raises(InvalidStateError):
        svc.delete(project.id, confirm="P-1")

    svc.archive(project.id)
    with pytest.raises(InvalidInputError):
        svc.delete(project.id, confirm="틀림")
    assert project.id in uow.store.projects

    svc.delete(project.id, confirm="P-1")

    assert uow.store.projects == {}
    last = uow.store.audit[-1]
    assert last.action == "deleted"
    assert last.diff["code"] == ["P-1", None]
    assert svc.find(archived=None) == []


# ---------------------------------------------------------------- 순서


def test_순서_이동(svc: ProjectService, uow: MemoryUnitOfWorkFactory) -> None:
    for code in "ABC":
        svc.create(draft(code))
    c = svc.find()[2]

    svc.move(c.id, "up")
    assert [p.code for p in svc.find()] == ["A", "C", "B"]
    svc.move(c.id, "up")
    svc.move(c.id, "up")  # 맨 위에서는 그대로
    assert [p.code for p in svc.find()] == ["C", "A", "B"]
    svc.move(svc.find()[2].id, "down")  # 맨 아래에서는 그대로
    assert [p.code for p in svc.find()] == ["C", "A", "B"]
    assert all(e.action == "created" for e in uow.store.audit)  # 순서는 이력에 남기지 않음


def test_유형_자동완성_목록(svc: ProjectService) -> None:
    svc.create(draft("A", type="구축"))
    svc.create(draft("B", type="유지보수"))
    svc.create(draft("C", type="구축"))

    assert svc.types() == ["구축", "유지보수"]
