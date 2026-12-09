"""메일 스레드 처리 기록 (ADR 0013) — 사람이 남기는 '어떻게 처리했나'.

- 상태: 응답 대기 → 검토 중 → 완료. 완료면 처리 방법(메일 회신·포털 회신·전화/회의·
  조치 불필요·기타)을 고르고 메모를 남긴다. 기타는 메모가 있어야 한다.
- 기록이 없으면 자동 판정: 마지막 메일이 받은 메일이면 '응답 대기', 아니면 상태 없음.
- 사람의 기록이 자동 판정보다 우선한다. 단, 완료로 기록한 뒤 **새로 받은 메일**이 들어오면
  (수집 시각이 기록 시각보다 나중) 다시 '응답 대기'로 본다. 기록은 지우지 않으므로
  이전 완료 내용은 남는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError
from dpm.domain.mail_store import Mail, MailDirection

NOTE_MAX = 1000


class HandlingStatus(StrEnum):
    WAITING = "waiting"
    REVIEWING = "reviewing"
    DONE = "done"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]


_STATUS_LABELS = {
    HandlingStatus.WAITING: "응답 대기",
    HandlingStatus.REVIEWING: "검토 중",
    HandlingStatus.DONE: "완료",
}


class ResolutionMethod(StrEnum):
    MAIL_REPLY = "mail_reply"
    PORTAL_REPLY = "portal_reply"
    CALL_MEETING = "call_meeting"
    NO_ACTION = "no_action"
    OTHER = "other"

    @property
    def label(self) -> str:
        return _METHOD_LABELS[self]


_METHOD_LABELS = {
    ResolutionMethod.MAIL_REPLY: "메일 회신",
    ResolutionMethod.PORTAL_REPLY: "포털 회신",
    ResolutionMethod.CALL_MEETING: "전화·회의",
    ResolutionMethod.NO_ACTION: "조치 불필요",
    ResolutionMethod.OTHER: "기타",
}


@dataclass(frozen=True, slots=True)
class ThreadHandling:
    """스레드 하나의 처리 기록 (가장 최근 것). 이력은 audit_log 에 남는다."""

    AUDIT_ENTITY: ClassVar[str] = "mail_handling"

    thread_id: str
    status: HandlingStatus
    method: ResolutionMethod | None
    note: str
    updated_at: datetime

    @property
    def id(self) -> str:
        return self.thread_id

    def audit_fields(self) -> dict[str, JsonValue]:
        return {
            "status": self.status.value,
            "method": self.method.value if self.method else None,
            "note": self.note,
        }

    @classmethod
    def record(
        cls, thread_id: str, *, status: str, method: str = "", note: str = "", now: datetime
    ) -> ThreadHandling:
        """화면 입력 → 기록. 완료가 아니면 처리 방법은 버린다 (메모는 남긴다)."""
        errors: dict[str, str] = {}
        try:
            state = HandlingStatus(status.strip())
        except ValueError:
            raise InvalidInputError({"status": "처리 상태를 고르세요"}) from None
        text = note.strip()
        if len(text) > NOTE_MAX:
            errors["note"] = f"메모는 {NOTE_MAX}자까지 쓸 수 있습니다"
        how: ResolutionMethod | None = None
        if state is HandlingStatus.DONE:
            try:
                how = ResolutionMethod(method.strip())
            except ValueError:
                errors["method"] = "어떻게 처리했는지 고르세요"
            if how is ResolutionMethod.OTHER and not text:
                errors["note"] = "기타를 골랐으면 메모에 처리 내용을 적으세요"
        if errors:
            raise InvalidInputError(errors)
        return cls(thread_id, state, how, text, now)


def last_received_at(mails: Sequence[Mail]) -> datetime | None:
    """받은 메일 중 가장 늦게 수집된 시각."""
    return max((m.fetched_at for m in mails if m.direction is MailDirection.IN), default=None)


def reopened(handling: ThreadHandling | None, mails: Sequence[Mail]) -> bool:
    """완료로 기록한 뒤 새 메일을 받았는지."""
    if handling is None or handling.status is not HandlingStatus.DONE:
        return False
    last_in = last_received_at(mails)
    return last_in is not None and last_in > handling.updated_at


def effective_status(
    handling: ThreadHandling | None, mails: Sequence[Mail]
) -> HandlingStatus | None:
    """지금 보여 줄 처리 상태. mails 는 오래된 것부터."""
    if reopened(handling, mails):
        return HandlingStatus.WAITING
    if handling is not None:
        return handling.status
    if mails and mails[-1].direction is MailDirection.IN:
        return HandlingStatus.WAITING
    return None
