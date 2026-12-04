"""프로젝트 특성 Sql 리포지토리 — 대소문자 무시 유일성, 순서, 프로젝트 삭제 시 함께 삭제."""

from __future__ import annotations

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import DatabaseError
from dpm.domain.projects import ProjectDraft
from dpm.domain.traits import ProjectTrait, TraitKind
from dpm.services.projects import ProjectService
from dpm.services.traits import ProjectTraitService
from tests.fakes.clock import FixedClock


def test_추가_순서_대소문자_무시_제거_프로젝트_삭제(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    projects = ProjectService(uow_factory, clock)
    traits = ProjectTraitService(uow_factory, clock)
    p = projects.create(ProjectDraft(code="P", name="n"))

    traits.add(p.id, "keyword", "콜봇, AICC")
    clock.advance(minutes=1)
    traits.add(p.id, "folder", "INBOX/고객A")
    traits.remove(p.id, "keyword", "aicc")

    with uow_factory() as uow:
        assert [(t.kind, t.value) for t in uow.traits.for_project(p.id)] == [
            (TraitKind.KEYWORD, "콜봇"),
            (TraitKind.FOLDER, "INBOX/고객A"),
        ]

    projects.archive(p.id)
    projects.delete(p.id, confirm="P")
    with uow_factory() as uow:
        assert uow.traits.for_project(p.id) == []


def test_같은_값은_대소문자가_달라도_DB_가_막는다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    p = ProjectService(uow_factory, clock).create(ProjectDraft(code="P", name="n"))

    def trait(value: str) -> ProjectTrait:
        return ProjectTrait(
            project_id=p.id, kind=TraitKind.KEYWORD, value=value, added_at=clock.now()
        )

    with pytest.raises(DatabaseError), uow_factory() as uow:
        uow.traits.add(trait("AICC"))
        uow.traits.add(trait("aicc"))
