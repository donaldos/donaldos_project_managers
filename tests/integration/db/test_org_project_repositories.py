"""조직·프로젝트 Sql 리포지토리 + 서비스 — 실제 SQLite 에서 저장·조회·제약·트랜잭션."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import Engine, text

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import ConflictError, DatabaseError
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrganizationDraft, OrgKind
from dpm.domain.projects import Priority, ProjectDraft, ProjectStatus
from dpm.services.audit import AuditService
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from tests.fakes.clock import FixedClock


@pytest.fixture
def orgs(uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> OrganizationService:
    return OrganizationService(uow_factory, clock)


@pytest.fixture
def projects(uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> ProjectService:
    return ProjectService(uow_factory, clock)


def test_프로젝트_왕복(projects: ProjectService, orgs: OrganizationService) -> None:
    org = orgs.create(OrganizationDraft(name="ACME", kind="partner", domains="acme.com"))
    created = projects.create(
        ProjectDraft(
            code="P-1",
            name="이름",
            org_id=org.id,
            type="구축",
            status="maintenance",
            priority="high",
            start_date="2026-12-01",
            end_date="2027-01-31",
            description="여러 줄\n설명",
        )
    )

    loaded = projects.get(created.id)

    assert loaded == created
    assert loaded.status is ProjectStatus.MAINTENANCE
    assert loaded.priority is Priority.HIGH
    assert loaded.end_date == date(2027, 1, 31)
    assert loaded.created_at.tzinfo is not None
    assert len(loaded.id) == 36
    assert orgs.get(org.id).kind is OrgKind.PARTNER


def test_코드·이름은_대소문자_구분_없이_찾는다(
    projects: ProjectService, orgs: OrganizationService
) -> None:
    projects.create(ProjectDraft(code="Prj-1", name="n"))
    orgs.create(OrganizationDraft(name="Acme"))

    with pytest.raises(InvalidInputError):
        projects.create(ProjectDraft(code="PRJ-1", name="n"))
    with pytest.raises(InvalidInputError):
        orgs.create(OrganizationDraft(name="ACME"))


def test_도메인_목록_수정은_순서를_지키고_빠진_것만_지운다(
    orgs: OrganizationService, engine: Engine
) -> None:
    org = orgs.create(OrganizationDraft(name="A", domains="a.com b.com c.com"))

    orgs.update(org.id, OrganizationDraft(name="A", domains="c.com a.com d.com"))

    assert orgs.get(org.id).domains == ("c.com", "a.com", "d.com")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT count(*) FROM organization_domains")).scalar()
    assert rows == 3


def test_조직을_삭제하면_도메인도_지워진다(orgs: OrganizationService, engine: Engine) -> None:
    org = orgs.create(OrganizationDraft(name="A", domains="a.com"))
    orgs.archive(org.id)

    orgs.delete(org.id, confirm="A")

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM organization_domains")).scalar() == 0
    # 지운 도메인은 다른 조직이 다시 쓸 수 있다
    assert orgs.create(OrganizationDraft(name="B", domains="a.com")).domains == ("a.com",)


def test_프로젝트가_쓰는_조직은_보관된_프로젝트가_있어도_삭제_불가(
    projects: ProjectService, orgs: OrganizationService
) -> None:
    org = orgs.create(OrganizationDraft(name="A"))
    project = projects.create(ProjectDraft(code="P", name="n", org_id=org.id))
    projects.archive(project.id)
    orgs.archive(org.id)

    with pytest.raises(ConflictError):
        orgs.delete(org.id, confirm="A")


def test_목록_필터와_정렬(projects: ProjectService, orgs: OrganizationService) -> None:
    org = orgs.create(OrganizationDraft(name="A"))
    a = projects.create(ProjectDraft(code="A", name="n", org_id=org.id))
    projects.create(ProjectDraft(code="B", name="n", status="waiting"))
    c = projects.create(ProjectDraft(code="C", name="n"))
    projects.archive(c.id)

    assert [p.code for p in projects.find()] == ["A", "B"]
    assert [p.code for p in projects.find(archived=True)] == ["C"]
    assert [p.code for p in projects.find(archived=None)] == ["A", "B", "C"]
    assert [p.code for p in projects.find(status=ProjectStatus.WAITING)] == ["B"]
    assert [p.id for p in projects.find(org_id=org.id)] == [a.id]

    projects.move(a.id, "down")
    assert [p.code for p in projects.find()] == ["B", "A"]


def test_이력은_변경과_같은_트랜잭션(
    uow_factory: SqlAlchemyUnitOfWorkFactory, projects: ProjectService
) -> None:
    project = projects.create(ProjectDraft(code="P", name="n"))

    with pytest.raises(DatabaseError), uow_factory() as uow:  # 같은 코드를 우회 저장 → 실패
        uow.projects.add(project)

    history = AuditService(uow_factory).history("project", project.id)
    assert [e.action for e in history] == ["created"]
    assert history[0].diff["name"] == [None, "n"]


def test_최근_이력(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    projects: ProjectService,
    orgs: OrganizationService,
    clock: FixedClock,
) -> None:
    projects.create(ProjectDraft(code="P", name="n"))
    clock.advance(minutes=1)
    orgs.create(OrganizationDraft(name="A"))

    recent = AuditService(uow_factory).recent()

    assert [e.entity for e in recent] == ["organization", "project"]
