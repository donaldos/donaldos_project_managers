"""Todo (4-1, ADR 0015) — 내가 할 일과 상대가 할 일을 한 목록에서.

- 담당: 나 / 상대. 상대 할 일은 '기다리는 일'로 따라간다.
- 상태: 할 일 → 완료 또는 취소. 완료·취소는 다시 열 수 있다.
- 출처: 메일(제안함에서 등록, 근거 메일 id) / 직접 입력. 이슈 출처는 3단계에서.
- 기한이 지난 '할 일' 은 지연.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError
from dpm.domain.projects import Priority

TITLE_MAX = 200
NOTE_MAX = 1000


class TodoOwner(StrEnum):
    ME = "me"
    OTHER = "other"

    @property
    def label(self) -> str:
        return "나" if self is TodoOwner.ME else "상대"


class TodoStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    DROPPED = "dropped"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]


_STATUS_LABELS = {TodoStatus.OPEN: "할 일", TodoStatus.DONE: "완료", TodoStatus.DROPPED: "취소"}


class TodoSource(StrEnum):
    MAIL = "mail"
    MANUAL = "manual"

    @property
    def label(self) -> str:
        return "메일" if self is TodoSource.MAIL else "직접"


@dataclass(frozen=True, slots=True)
class TodoFields:
    """화면에서 고칠 수 있는 값 (검사를 마친 것)."""

    title: str
    owner: TodoOwner
    due: date | None
    priority: Priority
    project_id: str | None
    note: str

    @classmethod
    def parse(cls, form: Mapping[str, str]) -> TodoFields:
        """폼 입력 → 값. 잘못된 것은 모아서 InvalidInputError (필드 옆에 표시)."""
        errors: dict[str, str] = {}
        title = " ".join(form.get("title", "").split())
        if not title:
            errors["title"] = "할 일을 적으세요"
        elif len(title) > TITLE_MAX:
            errors["title"] = f"할 일은 {TITLE_MAX}자까지 쓸 수 있습니다"
        owner = _enum(TodoOwner, form.get("owner", ""), TodoOwner.ME)
        priority = _enum(Priority, form.get("priority", ""), Priority.MEDIUM)
        due: date | None = None
        raw_due = form.get("due", "").strip()
        if raw_due:
            try:
                due = date.fromisoformat(raw_due)
            except ValueError:
                errors["due"] = "기한은 YYYY-MM-DD 로 적으세요"
        note = form.get("note", "").strip()
        if len(note) > NOTE_MAX:
            errors["note"] = f"메모는 {NOTE_MAX}자까지 쓸 수 있습니다"
        if errors:
            raise InvalidInputError(errors)
        project = form.get("project_id", "").strip() or None
        return cls(title, owner, due, priority, project, note)


@dataclass(frozen=True, slots=True)
class Todo:
    AUDIT_ENTITY: ClassVar[str] = "todo"

    id: str
    title: str
    owner: TodoOwner
    status: TodoStatus
    priority: Priority
    project_id: str | None
    due: date | None
    source: TodoSource
    mail_id: str | None  # 출처 메일 (메일을 지우면 NULL)
    note: str
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None = None  # 완료·취소한 시각

    @classmethod
    def create(
        cls,
        fields: TodoFields,
        *,
        id: str,
        source: TodoSource,
        mail_id: str | None = None,
        now: datetime,
    ) -> Todo:
        return cls(
            id=id,
            title=fields.title,
            owner=fields.owner,
            status=TodoStatus.OPEN,
            priority=fields.priority,
            project_id=fields.project_id,
            due=fields.due,
            source=source,
            mail_id=mail_id,
            note=fields.note,
            created_at=now,
            updated_at=now,
        )

    def edit(self, fields: TodoFields, *, now: datetime) -> Todo:
        return replace(
            self,
            title=fields.title,
            owner=fields.owner,
            due=fields.due,
            priority=fields.priority,
            project_id=fields.project_id,
            note=fields.note,
            updated_at=now,
        )

    def set_status(self, raw: str, *, now: datetime) -> Todo:
        status = _enum(TodoStatus, raw, None)
        if status is None:
            raise InvalidInputError({"status": "상태를 목록에서 고르세요"})
        if status is self.status:
            return self
        closed = None if status is TodoStatus.OPEN else now
        return replace(self, status=status, closed_at=closed, updated_at=now)

    def overdue(self, today: date) -> bool:
        return self.status is TodoStatus.OPEN and self.due is not None and self.due < today

    def audit_fields(self) -> dict[str, JsonValue]:
        return {
            "title": self.title,
            "owner": self.owner.value,
            "status": self.status.value,
            "priority": self.priority.value,
            "project_id": self.project_id,
            "due": self.due.isoformat() if self.due else None,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class TodoFilter:
    """목록 조건. status=None 이면 전부, owner/project 가 None 이면 거르지 않는다."""

    status: TodoStatus | None = TodoStatus.OPEN
    owner: TodoOwner | None = None
    project_id: str | None = None

    @classmethod
    def of(cls, *, status: str = "", owner: str = "", project: str = "") -> TodoFilter:
        st = None if status == "all" else _enum(TodoStatus, status, TodoStatus.OPEN)
        return cls(st, _enum(TodoOwner, owner, None), project.strip() or None)


def _enum[E: StrEnum, D](enum: type[E], raw: str, default: D) -> E | D:
    try:
        return enum(raw.strip())
    except ValueError:
        return default
