"""Todo (4-1, ADR 0015) — 목록·직접 추가·고치기·완료/취소/다시 열기.

메일에서 온 할 일은 제안함에서 승인할 때 만들어진다 (services/suggestions.py).
변경은 audit_log(entity 'todo')에 같은 트랜잭션으로 남긴다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, tzinfo

from dpm.core.errors import NotFoundError
from dpm.core.ids import IdFactory, new_id
from dpm.domain.audit import AuditAction
from dpm.domain.errors import InvalidInputError
from dpm.domain.todos import Todo, TodoFields, TodoFilter, TodoSource
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TodoView:
    """목록 한 줄 — 할 일과 출처 메일(스레드로 가는 링크용)."""

    todo: Todo
    thread_id: str | None
    mail_subject: str


class TodoService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, *, tz: tzinfo, ids: IdFactory = new_id
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._tz = tz
        self._ids = ids

    def today(self) -> date:
        return self._clock.now().astimezone(self._tz).date()

    def find(self, flt: TodoFilter) -> list[TodoView]:
        with self._uow_factory() as uow:
            todos = uow.todos.find(flt)
            mails = {}
            for t in todos:
                if t.mail_id and t.mail_id not in mails:
                    mails[t.mail_id] = uow.mails.get(t.mail_id)
        return [
            TodoView(
                t,
                mails[t.mail_id].thread_id if t.mail_id else None,
                mails[t.mail_id].subject if t.mail_id else "",
            )
            for t in todos
        ]

    def get(self, todo_id: str) -> Todo:
        with self._uow_factory() as uow:
            return _require(uow, todo_id)

    def create(self, form: dict[str, str]) -> Todo:
        """직접 입력한 할 일."""
        fields = TodoFields.parse(form)
        now = self._clock.now()
        todo = Todo.create(fields, id=self._ids(), source=TodoSource.MANUAL, now=now)
        with self._uow_factory() as uow:
            check_project(uow, fields.project_id)
            uow.todos.add(todo)
            record_change(uow.audit, AuditAction.CREATED, after=todo, at=now)
            uow.commit()
        log.info("할 일 추가", extra={"todo_id": todo.id})
        return todo

    def update(self, todo_id: str, form: dict[str, str]) -> Todo:
        fields = TodoFields.parse(form)
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, todo_id)
            check_project(uow, fields.project_id)
            after = before.edit(fields, now=now)
            uow.todos.update(after)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def set_status(self, todo_id: str, status: str) -> Todo:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, todo_id)
            after = before.set_status(status, now=now)
            if after is not before:
                uow.todos.update(after)
                record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
                uow.commit()
        return after


def check_project(uow: UnitOfWork, project_id: str | None) -> None:
    """프로젝트는 있고 보관되지 않은 것만 (없으면 미지정)."""
    if project_id is None:
        return
    project = uow.projects.get(project_id)
    if project is None or project.archived_at is not None:
        raise InvalidInputError({"project_id": "프로젝트를 목록에서 고르세요"})


def _require(uow: UnitOfWork, todo_id: str) -> Todo:
    try:
        return uow.todos.get(todo_id)
    except LookupError as exc:
        raise NotFoundError("할 일을 찾을 수 없습니다") from exc
