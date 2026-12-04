"""프로젝트 특성 Sql 리포지토리. value 열이 NOCASE 라 비교는 대소문자를 무시한다."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import ProjectTraitRow
from dpm.domain.traits import ProjectTrait, TraitKind


class SqlProjectTraitRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, trait: ProjectTrait) -> None:
        self._s.add(
            ProjectTraitRow(
                project_id=trait.project_id,
                kind=trait.kind.value,
                value=trait.value,
                added_at=trait.added_at,
            )
        )
        self._s.flush()

    def delete(self, project_id: str, kind: TraitKind, value: str) -> None:
        stmt = select(ProjectTraitRow).where(
            ProjectTraitRow.project_id == project_id,
            ProjectTraitRow.kind == kind.value,
            ProjectTraitRow.value == value,
        )
        row = self._s.scalars(stmt).first()
        if row is None:
            raise LookupError(f"특성이 없습니다: {project_id}/{kind.value}/{value}")
        self._s.delete(row)
        self._s.flush()

    def for_project(self, project_id: str) -> list[ProjectTrait]:
        stmt = (
            select(ProjectTraitRow)
            .where(ProjectTraitRow.project_id == project_id)
            .order_by(ProjectTraitRow.added_at, ProjectTraitRow.id)
        )
        return [
            ProjectTrait(
                project_id=r.project_id,
                kind=TraitKind(r.kind),
                value=r.value,
                added_at=r.added_at,
            )
            for r in self._s.scalars(stmt)
        ]
