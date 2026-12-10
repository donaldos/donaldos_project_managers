"""Todo·AI 제안함 Sql 리포지토리 (4-1·4-2, ADR 0015)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import SuggestionRow, TodoRow
from dpm.domain.projects import Priority
from dpm.domain.suggestions import Suggestion, SuggestionKind, SuggestionStatus
from dpm.domain.todos import Todo, TodoFilter, TodoOwner, TodoSource, TodoStatus

_PENDING = SuggestionStatus.PENDING.value


class SqlTodoRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, todo_id: str) -> Todo:
        row = self._s.get(TodoRow, todo_id)
        if row is None:
            raise LookupError(todo_id)
        return _todo(row)

    def add(self, todo: Todo) -> None:
        row = TodoRow(id=todo.id)
        _fill_todo(row, todo)
        self._s.add(row)
        self._s.flush()

    def update(self, todo: Todo) -> None:
        row = self._s.get(TodoRow, todo.id)
        if row is None:
            raise LookupError(todo.id)
        _fill_todo(row, todo)
        self._s.flush()

    def find(self, flt: TodoFilter) -> list[Todo]:
        stmt = select(TodoRow)
        if flt.status is not None:
            stmt = stmt.where(TodoRow.status == flt.status.value)
        if flt.owner is not None:
            stmt = stmt.where(TodoRow.owner == flt.owner.value)
        if flt.project_id is not None:
            stmt = stmt.where(TodoRow.project_id == flt.project_id)
        stmt = stmt.order_by(
            (TodoRow.status != TodoStatus.OPEN.value),  # 할 일 먼저
            TodoRow.due.is_(None),
            TodoRow.due,
            TodoRow.created_at,
            TodoRow.id,
        )
        return [_todo(r) for r in self._s.scalars(stmt)]


class SqlSuggestionRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, suggestion_id: str) -> Suggestion:
        row = self._s.get(SuggestionRow, suggestion_id)
        if row is None:
            raise LookupError(suggestion_id)
        return _suggestion(row)

    def add(self, suggestion: Suggestion) -> None:
        row = SuggestionRow(id=suggestion.id)
        _fill_suggestion(row, suggestion)
        self._s.add(row)
        self._s.flush()

    def update(self, suggestion: Suggestion) -> None:
        row = self._s.get(SuggestionRow, suggestion.id)
        if row is None:
            raise LookupError(suggestion.id)
        _fill_suggestion(row, suggestion)
        self._s.flush()

    def delete(self, suggestion_id: str) -> None:
        row = self._s.get(SuggestionRow, suggestion_id)
        if row is not None:
            self._s.delete(row)
            self._s.flush()

    def of_mail(self, mail_id: str, kind: SuggestionKind) -> list[Suggestion]:
        stmt = (
            select(SuggestionRow)
            .where(SuggestionRow.mail_id == mail_id, SuggestionRow.kind == kind.value)
            .order_by(SuggestionRow.created_at, SuggestionRow.id)
        )
        return [_suggestion(r) for r in self._s.scalars(stmt)]

    def pending(self, kind: SuggestionKind | None = None) -> list[Suggestion]:
        stmt = select(SuggestionRow).where(SuggestionRow.status == _PENDING)
        if kind is not None:
            stmt = stmt.where(SuggestionRow.kind == kind.value)
        stmt = stmt.order_by(SuggestionRow.created_at.desc(), SuggestionRow.id)
        return [_suggestion(r) for r in self._s.scalars(stmt)]

    def count_pending(self) -> int:
        stmt = select(func.count()).where(SuggestionRow.status == _PENDING)
        return int(self._s.scalar(stmt) or 0)


def _fill_todo(row: TodoRow, todo: Todo) -> None:
    row.title = todo.title
    row.owner = todo.owner.value
    row.status = todo.status.value
    row.priority = todo.priority.value
    row.project_id = todo.project_id
    row.due = todo.due
    row.source = todo.source.value
    row.mail_id = todo.mail_id
    row.note = todo.note
    row.created_at = todo.created_at
    row.updated_at = todo.updated_at
    row.closed_at = todo.closed_at


def _todo(row: TodoRow) -> Todo:
    return Todo(
        id=row.id,
        title=row.title,
        owner=TodoOwner(row.owner),
        status=TodoStatus(row.status),
        priority=Priority(row.priority),
        project_id=row.project_id,
        due=row.due,
        source=TodoSource(row.source),
        mail_id=row.mail_id,
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
        closed_at=row.closed_at,
    )


def _fill_suggestion(row: SuggestionRow, s: Suggestion) -> None:
    row.kind = s.kind.value
    row.mail_id = s.mail_id
    row.key = s.key
    row.payload = dict(s.payload)
    row.status = s.status.value
    row.created_at = s.created_at
    row.decided_at = s.decided_at
    row.result_id = s.result_id


def _suggestion(row: SuggestionRow) -> Suggestion:
    return Suggestion(
        id=row.id,
        kind=SuggestionKind(row.kind),
        mail_id=row.mail_id,
        key=row.key,
        payload=dict(row.payload),
        status=SuggestionStatus(row.status),
        created_at=row.created_at,
        decided_at=row.decided_at,
        result_id=row.result_id,
    )
