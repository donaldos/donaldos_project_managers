"""AI 제안함 (ADR 0003·0015) — 할 일 제안을 검토해 Todo 로 등록하거나 무시한다.

- 제안은 AI 정리를 저장할 때 같은 트랜잭션에서 만든다 (`sync_digest_suggestions`).
- 승인 = Todo 생성 + 제안 상태 기록 + Todo 이력, 한 트랜잭션. AI 가 직접 Todo 를 만들지 않는다.
- 제안 화면의 기본값: 할 일 = 후보 글, 담당 = 후보 담당(미정이면 나), 기한 = 후보 기한,
  프로젝트 = 메일 스레드의 지금 분류(사람의 지정 포함).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from dpm.core.errors import NotFoundError
from dpm.core.ids import IdFactory, new_id
from dpm.domain.audit import AuditAction
from dpm.domain.mail_digest import MailDigest
from dpm.domain.mail_store import Mail
from dpm.domain.suggestions import (
    Suggestion,
    SuggestionKind,
    plan_todo_suggestions,
)
from dpm.domain.todos import Todo, TodoFields, TodoOwner, TodoSource
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change
from dpm.services.todos import check_project

log = logging.getLogger(__name__)


def sync_digest_suggestions(
    uow: UnitOfWork, digest: MailDigest, *, now: datetime, ids: Callable[[], str] = new_id
) -> int:
    """정리의 할 일 후보를 제안으로 (바뀐 pending 은 바꾸고, 결정한 것은 그대로). 새 제안 수."""
    existing = uow.suggestions.of_mail(digest.mail_id, SuggestionKind.TODO)
    plan = plan_todo_suggestions(digest, existing, now=now, new_id=ids)
    for sid in plan.drop:
        uow.suggestions.delete(sid)
    for s in plan.add:
        uow.suggestions.add(s)
    return len(plan.add)


@dataclass(frozen=True, slots=True)
class SuggestionItem:
    """제안함 한 줄 — 제안, 근거 메일, 등록 폼의 기본값."""

    suggestion: Suggestion
    mail: Mail
    defaults: dict[str, str]


class SuggestionService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, *, ids: IdFactory = new_id
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._ids = ids

    def count_pending(self) -> int:
        with self._uow_factory() as uow:
            return uow.suggestions.count_pending()

    def inbox(self) -> list[SuggestionItem]:
        """검토 대기 할 일 제안, 최근 것부터."""
        with self._uow_factory() as uow:
            items: list[SuggestionItem] = []
            for s in uow.suggestions.pending(SuggestionKind.TODO):
                mail = uow.mails.get(s.mail_id)
                items.append(SuggestionItem(s, mail, _todo_defaults(uow, s, mail)))
        return items

    def of_thread(self, thread_id: str) -> dict[str, dict[str, Suggestion]]:
        """스레드 안 메일마다 할 일 제안 {mail_id: {후보 글: 제안}} — 정리 화면의 상태 표시용."""
        with self._uow_factory() as uow:
            result: dict[str, dict[str, Suggestion]] = {}
            for mail in uow.mails.in_thread(thread_id):
                found = uow.suggestions.of_mail(mail.id, SuggestionKind.TODO)
                if found:
                    result[mail.id] = {str(s.payload.get("text", "")): s for s in found}
        return result

    def accept_todo(self, suggestion_id: str, form: Mapping[str, str]) -> Todo:
        """제안을 (고친 값으로) Todo 로 등록한다."""
        fields = TodoFields.parse(form)
        now = self._clock.now()
        with self._uow_factory() as uow:
            suggestion = _require(uow, suggestion_id)
            check_project(uow, fields.project_id)
            todo = Todo.create(
                fields,
                id=self._ids(),
                source=TodoSource.MAIL,
                mail_id=suggestion.mail_id,
                now=now,
            )
            done = suggestion.accept(todo.id, edited=_edited(suggestion, fields), now=now)
            uow.todos.add(todo)
            uow.suggestions.update(done)
            record_change(uow.audit, AuditAction.CREATED, after=todo, at=now)
            uow.commit()
        log.info("제안 승인", extra={"suggestion_id": suggestion_id, "status": done.status.value})
        return todo

    def dismiss(self, suggestion_id: str) -> Suggestion:
        now = self._clock.now()
        with self._uow_factory() as uow:
            done = _require(uow, suggestion_id).dismiss(now=now)
            uow.suggestions.update(done)
            uow.commit()
        return done


def _todo_defaults(uow: UnitOfWork, s: Suggestion, mail: Mail) -> dict[str, str]:
    owner = str(s.payload.get("owner", ""))
    classification = uow.classifications.of_thread(mail.thread_id)
    project = classification.project_id if classification else None
    return {
        "title": str(s.payload.get("text", "")),
        "owner": owner if owner in {o.value for o in TodoOwner} else TodoOwner.ME.value,
        "due": str(s.payload.get("due", "")),
        "project_id": project or "",
        "priority": "medium",
        "note": "",
    }


def _edited(s: Suggestion, fields: TodoFields) -> bool:
    """AI 후보에서 내용(글·담당·기한)을 고쳤는지 — 프로젝트·우선순위는 사람이 정하는 값이라 뺀다."""
    text = " ".join(str(s.payload.get("text", "")).split())
    owner = str(s.payload.get("owner", ""))
    due = str(s.payload.get("due", ""))
    owner_changed = owner in {o.value for o in TodoOwner} and owner != fields.owner.value
    due_now = fields.due.isoformat() if fields.due else ""
    return text != fields.title or owner_changed or due != due_now


def _require(uow: UnitOfWork, suggestion_id: str) -> Suggestion:
    try:
        return uow.suggestions.get(suggestion_id)
    except LookupError as exc:
        raise NotFoundError("제안을 찾을 수 없습니다") from exc
