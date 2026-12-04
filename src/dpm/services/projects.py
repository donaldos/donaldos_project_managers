"""프로젝트 유스케이스 — 등록·수정·보관·복원·완전 삭제·순서 이동, 모든 변경은 audit_log 에 기록."""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

from dpm.core.errors import NotFoundError
from dpm.core.ids import IdFactory, new_id
from dpm.domain.audit import AuditAction
from dpm.domain.errors import InvalidInputError
from dpm.domain.projects import Project, ProjectDraft, ProjectFields, ProjectStatus
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change

Direction = Literal["up", "down"]


class ProjectService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, *, ids: IdFactory = new_id
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._ids = ids

    # ------------------------------------------------------------ 조회

    def find(
        self,
        *,
        archived: bool | None = False,
        status: ProjectStatus | None = None,
        org_id: str | None = None,
    ) -> list[Project]:
        with self._uow_factory() as uow:
            return uow.projects.find(archived=archived, status=status, org_id=org_id)

    def get(self, project_id: str) -> Project:
        with self._uow_factory() as uow:
            return _require(uow, project_id)

    def types(self) -> list[str]:
        with self._uow_factory() as uow:
            return uow.projects.types()

    # ------------------------------------------------------------ 변경

    def create(self, draft: ProjectDraft) -> Project:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            _check_references(uow, fields, own_id=None, current_org=None)
            project = Project.create(
                id=self._ids(),
                fields=fields,
                sort_order=uow.projects.max_sort_order() + 1,  # 목록 맨 뒤
                now=now,
            )
            uow.projects.add(project)
            record_change(uow.audit, AuditAction.CREATED, after=project, at=now)
            uow.commit()
        return project

    def update(self, project_id: str, draft: ProjectDraft) -> Project:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, project_id)
            _check_references(uow, fields, own_id=project_id, current_org=before.org_id)
            after = before.edit(fields, now=now)
            if after.audit_fields() == before.audit_fields():
                return before  # 바뀐 것 없음 — 수정 시각도 그대로 둔다
            uow.projects.update(after)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def archive(self, project_id: str) -> Project:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, project_id)
            after = before.archive(now=now)
            uow.projects.update(after)
            record_change(uow.audit, AuditAction.ARCHIVED, before=before, after=after, at=now)
            uow.commit()
        return after

    def restore(self, project_id: str) -> Project:
        """복원하면 사용 중 목록의 맨 뒤로 간다."""
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, project_id)
            after = replace(before.restore(now=now), sort_order=uow.projects.max_sort_order() + 1)
            uow.projects.update(after)
            record_change(uow.audit, AuditAction.RESTORED, before=before, after=after, at=now)
            uow.commit()
        return after

    def delete(self, project_id: str, *, confirm: str) -> None:
        """보관된 프로젝트만, 코드를 정확히 입력했을 때만 완전히 삭제한다."""
        now = self._clock.now()
        with self._uow_factory() as uow:
            project = _require(uow, project_id)
            project.check_deletable(confirm)
            uow.projects.delete(project_id)
            record_change(uow.audit, AuditAction.DELETED, before=project, at=now)
            uow.commit()

    def move(self, project_id: str, direction: Direction) -> None:
        """사용 중 목록에서 한 칸 위·아래로. 끝에 있으면 그대로. 순서는 이력에 남기지 않는다."""
        with self._uow_factory() as uow:
            _require(uow, project_id)
            ordered = uow.projects.find(archived=False)
            index = next((i for i, p in enumerate(ordered) if p.id == project_id), None)
            if index is None:
                return  # 보관된 프로젝트는 순서가 없다
            target = index - 1 if direction == "up" else index + 1
            if not 0 <= target < len(ordered):
                return
            ordered[index], ordered[target] = ordered[target], ordered[index]
            for position, project in enumerate(ordered, start=1):
                if project.sort_order != position:
                    uow.projects.update(replace(project, sort_order=position))
            uow.commit()


def _require(uow: UnitOfWork, project_id: str) -> Project:
    project = uow.projects.get(project_id)
    if project is None:
        raise NotFoundError("프로젝트를 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
    return project


def _check_references(
    uow: UnitOfWork, fields: ProjectFields, *, own_id: str | None, current_org: str | None
) -> None:
    errors: dict[str, str] = {}
    same_code = uow.projects.get_by_code(fields.code)
    if same_code is not None and same_code.id != own_id:
        errors["code"] = f"이미 쓰는 코드입니다: {same_code.code} ({same_code.name})"
    if fields.org_id is not None:
        org = uow.organizations.get(fields.org_id)
        if org is None:
            errors["org_id"] = "고객사를 목록에서 고르세요"
        elif org.archived and fields.org_id != current_org:
            errors["org_id"] = f"보관된 조직은 고를 수 없습니다: {org.name}"
    if errors:
        raise InvalidInputError(errors)
