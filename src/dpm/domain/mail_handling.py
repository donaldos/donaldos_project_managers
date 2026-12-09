"""메일 처리 기록 (ADR 0013) — 받은 메일 한 통마다 '어떻게 처리했나'를 남긴다.

- 상태: 응답 대기 → 검토 중 → 완료. 완료면 처리 방법(메일 회신·포털 회신·전화/회의·
  조치 불필요·기타)을 고르고 메모를 남긴다. 기타는 메모가 있어야 한다.
- 처리 대상은 **받은 메일**만. 보낸 메일은 상태가 없다.
- 기록이 없는 받은 메일: 그 뒤에 내가 메일로 답했으면 상태 없음(답함), 아니면 '응답 대기'.
  새 메일이 오면 기록이 없는 메일이 하나 늘어나므로 저절로 '응답 대기'가 된다.
- 스레드 상태 = 메일들의 상태를 모은 것: 응답 대기가 하나라도 있으면 응답 대기,
  아니면 검토 중이 있으면 검토 중, 아니면 완료가 있으면 완료, 모두 없으면 상태 없음.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
# 스레드 상태를 정할 때 앞에 있는 것이 이긴다
_PRIORITY = (HandlingStatus.WAITING, HandlingStatus.REVIEWING, HandlingStatus.DONE)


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
class MailHandling:
    """받은 메일 한 통의 처리 기록 (가장 최근 것). 이력은 audit_log 에 남는다."""

    AUDIT_ENTITY: ClassVar[str] = "mail_handling"

    mail_id: str
    status: HandlingStatus
    method: ResolutionMethod | None
    note: str
    updated_at: datetime

    @property
    def id(self) -> str:
        return self.mail_id

    def audit_fields(self) -> dict[str, JsonValue]:
        return {
            "status": self.status.value,
            "method": self.method.value if self.method else None,
            "note": self.note,
        }

    @classmethod
    def record(
        cls, mail_id: str, *, status: str, method: str = "", note: str = "", now: datetime
    ) -> MailHandling:
        """화면 입력 → 기록. 완료가 아니면 처리 방법은 버린다 (메모는 남긴다)."""
        try:
            state = HandlingStatus(status.strip())
        except ValueError:
            raise InvalidInputError({"status": "처리 상태를 고르세요"}) from None
        errors: dict[str, str] = {}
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
        return cls(mail_id, state, how, text, now)


def mail_statuses(
    mails: Sequence[Mail], handling: Mapping[str, MailHandling]
) -> dict[str, HandlingStatus | None]:
    """{mail_id: 지금 상태}. mails 는 한 스레드의 메일, 오래된 것부터."""
    result: dict[str, HandlingStatus | None] = {}
    replied = False  # 이 메일 뒤에 내가 보낸 메일이 있는지 (뒤에서부터 본다)
    for m in reversed(mails):
        if m.direction is MailDirection.OUT:
            replied = True
            result[m.id] = None
            continue
        record = handling.get(m.id)
        if record is not None:
            result[m.id] = record.status
        else:
            result[m.id] = None if replied else HandlingStatus.WAITING
    return result


def thread_status(statuses: Mapping[str, HandlingStatus | None]) -> HandlingStatus | None:
    present = set(statuses.values())
    return next((s for s in _PRIORITY if s in present), None)
