"""프로젝트 멤버 Sql 리포지토리."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import ProjectMemberRow
from dpm.domain.members import ProjectMember, ProjectRole


class SqlProjectMemberRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, member: ProjectMember) -> None:
        self._s.add(
            ProjectMemberRow(
                project_id=member.project_id,
                contact_id=member.contact_id,
                role=member.role.value,
                added_at=member.added_at,
            )
        )
        self._s.flush()

    def update(self, member: ProjectMember) -> None:
        row = self._s.get(ProjectMemberRow, (member.project_id, member.contact_id))
        if row is None:
            raise LookupError(f"멤버가 없습니다: {member.project_id}/{member.contact_id}")
        row.role = member.role.value
        self._s.flush()

    def delete(self, project_id: str, contact_id: str) -> None:
        row = self._s.get(ProjectMemberRow, (project_id, contact_id))
        if row is None:
            raise LookupError(f"멤버가 없습니다: {project_id}/{contact_id}")
        self._s.delete(row)
        self._s.flush()

    def get(self, project_id: str, contact_id: str) -> ProjectMember | None:
        row = self._s.get(ProjectMemberRow, (project_id, contact_id))
        return None if row is None else _member(row)

    def for_project(self, project_id: str) -> list[ProjectMember]:
        stmt = (
            select(ProjectMemberRow)
            .where(ProjectMemberRow.project_id == project_id)
            .order_by(ProjectMemberRow.added_at, ProjectMemberRow.contact_id)
        )
        return [_member(r) for r in self._s.scalars(stmt)]

    def for_contact(self, contact_id: str) -> list[ProjectMember]:
        stmt = (
            select(ProjectMemberRow)
            .where(ProjectMemberRow.contact_id == contact_id)
            .order_by(ProjectMemberRow.added_at, ProjectMemberRow.project_id)
        )
        return [_member(r) for r in self._s.scalars(stmt)]


def _member(row: ProjectMemberRow) -> ProjectMember:
    return ProjectMember(
        project_id=row.project_id,
        contact_id=row.contact_id,
        role=ProjectRole(row.role),
        added_at=row.added_at,
    )
