"""AI 제안함 (ADR 0003·0015) — AI 결과는 여기로만 들어오고, 사람이 승인·수정·무시한다.

- 지금 종류는 할 일(todo) 하나 — AI 정리(ADR 0014)의 할 일 후보에서 만든다.
  분류·이슈·일정·연락처 제안은 같은 테이블에 kind 만 달리해 붙인다.
- 같은 메일·같은 내용의 제안은 `key` 로 하나만 둔다. 다시 정리해서 후보가 바뀌면
  아직 검토하지 않은(pending) 제안만 새 후보로 바꾸고, 결정한 제안은 그대로 둔다.
- 승인은 해당 서비스가 실제 레코드(Todo)를 만들 때 함께 기록한다. 내용을 고쳐 승인하면 '수정 승인'.
  승인·무시 기록은 나중에 정확도 평가 정답셋으로 쓴다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from dpm.domain.errors import InvalidStateError
from dpm.domain.mail_digest import MailDigest


class SuggestionKind(StrEnum):
    TODO = "todo"

    @property
    def label(self) -> str:
        return {"todo": "할 일"}[self.value]


class SuggestionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    EDITED = "edited"  # 고쳐서 승인
    DISMISSED = "dismissed"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]


_STATUS_LABELS = {
    SuggestionStatus.PENDING: "검토 대기",
    SuggestionStatus.ACCEPTED: "등록",
    SuggestionStatus.EDITED: "고쳐서 등록",
    SuggestionStatus.DISMISSED: "무시",
}


@dataclass(frozen=True, slots=True)
class Suggestion:
    id: str
    kind: SuggestionKind
    mail_id: str  # 근거 메일
    key: str  # 같은 제안을 알아보는 열쇠 (suggestion_key)
    payload: Mapping[str, Any]  # todo: {text, owner(me/other/unknown), due(YYYY-MM-DD|"")}
    status: SuggestionStatus
    created_at: datetime
    decided_at: datetime | None = None
    result_id: str | None = None  # 승인해서 만든 레코드 (todo id)

    @property
    def pending(self) -> bool:
        return self.status is SuggestionStatus.PENDING

    def accept(self, result_id: str, *, edited: bool, now: datetime) -> Suggestion:
        self._require_pending()
        status = SuggestionStatus.EDITED if edited else SuggestionStatus.ACCEPTED
        return replace(self, status=status, decided_at=now, result_id=result_id)

    def dismiss(self, *, now: datetime) -> Suggestion:
        self._require_pending()
        return replace(self, status=SuggestionStatus.DISMISSED, decided_at=now)

    def _require_pending(self) -> None:
        if not self.pending:
            raise InvalidStateError(f"이미 처리한 제안입니다 ({self.status.label})")


def suggestion_key(kind: SuggestionKind, mail_id: str, text: str) -> str:
    """종류 + 메일 + 내용(공백·대소문자 무시). 0013 마이그레이션의 채우기도 같은 식을 쓴다."""
    norm = " ".join(text.split()).casefold()
    return hashlib.sha256(f"{kind.value}\n{mail_id}\n{norm}".encode()).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class SuggestionPlan:
    add: tuple[Suggestion, ...]
    drop: tuple[str, ...]  # 지울 pending 제안 id


def plan_todo_suggestions(
    digest: MailDigest,
    existing: Sequence[Suggestion],
    *,
    now: datetime,
    new_id: Callable[[], str],
) -> SuggestionPlan:
    """정리의 할 일 후보 → 제안. existing = 이 메일의 기존 할 일 제안 (모든 상태)."""
    known = {s.key: s for s in existing}
    wanted: dict[str, Suggestion] = {}
    for todo in digest.todos:
        key = suggestion_key(SuggestionKind.TODO, digest.mail_id, todo.text)
        if key in wanted or key in known:
            continue
        payload = {
            "text": todo.text,
            "owner": todo.owner.value,
            "due": todo.due.isoformat() if todo.due else "",
        }
        wanted[key] = Suggestion(
            id=new_id(),
            kind=SuggestionKind.TODO,
            mail_id=digest.mail_id,
            key=key,
            payload=payload,
            status=SuggestionStatus.PENDING,
            created_at=now,
        )
    keep = _todo_keys(digest)
    drop = tuple(s.id for s in existing if s.pending and s.key not in keep)
    return SuggestionPlan(tuple(wanted.values()), drop)


def _todo_keys(digest: MailDigest) -> set[str]:
    return {suggestion_key(SuggestionKind.TODO, digest.mail_id, t.text) for t in digest.todos}
