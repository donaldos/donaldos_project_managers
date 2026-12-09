"""메일 목록 조회 조건과 결과 (2-8).

- 목록은 스레드 단위. 최근 메일이 온 스레드부터.
- 처리 상태(ADR 0013): 받은 메일마다 기록, 기록이 없으면 그 뒤에 내가 답하지 않았을 때 '응답 대기'.
  스레드 상태는 메일 상태를 모은 것 (domain/mail_handling.py).
- 프로젝트별·미분류 필터는 규칙 분류(2-4, ADR 0010) 결과를 쓴다. 미분류 = 업무인데 프로젝트 없음.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from dpm.domain.classification import MailClassification, ThreadClassification
from dpm.domain.mail_body import BodyParts, split_body
from dpm.domain.mail_handling import HandlingStatus, MailHandling, mail_statuses, thread_status
from dpm.domain.mail_store import Mail, MailDirection, MailThread

PAGE_SIZE = 50
QUERY_MAX = 100
ID_MAX = 36
PERIODS: dict[int, str] = {7: "1주", 30: "1개월", 90: "3개월", 365: "1년"}  # 0 = 전체
_TRUE = ("1", "true", "on")
_STATUSES = frozenset(s.value for s in HandlingStatus)


@dataclass(frozen=True, slots=True)
class MailFilter:
    query: str = ""  # 제목·보낸 사람·받는 사람(주소·이름)에 들어 있는 글자
    sender: str = ""  # 보낸 사람 주소·이름에 들어 있는 글자
    days: int = 0  # 마지막 메일이 최근 며칠 안 (0 = 전체)
    status: str = ""  # 이 처리 상태만 (HandlingStatus 값, "" = 전체)
    project: str = ""  # 이 프로젝트로 분류된 스레드만 (프로젝트 id)
    unclassified: bool = False  # 미분류(업무인데 프로젝트 없음)만
    page: int = 1

    @classmethod
    def of(
        cls,
        *,
        query: str = "",
        sender: str = "",
        days: str = "",
        awaiting: str = "",
        status: str = "",
        project: str = "",
        unclassified: str = "",
        page: str = "",
    ) -> MailFilter:
        """화면 주소의 값(문자열) → 조건. 모르는 값은 기본값으로 (오류를 내지 않음)."""
        period = int(days) if days.isdigit() and int(days) in PERIODS else 0
        number = int(page) if page.isdigit() and int(page) > 0 else 1
        only_unclassified = unclassified in _TRUE
        state = status if status in _STATUSES else ""
        if not state and awaiting in _TRUE:  # 예전 주소(?awaiting=1)
            state = HandlingStatus.WAITING.value
        return cls(
            query=query.strip()[:QUERY_MAX],
            sender=sender.strip()[:QUERY_MAX],
            days=period,
            status=state,
            project="" if only_unclassified else project.strip()[:ID_MAX],
            unclassified=only_unclassified,
            page=number,
        )

    @property
    def offset(self) -> int:
        return (self.page - 1) * PAGE_SIZE

    @property
    def active(self) -> bool:
        return bool(
            self.query
            or self.sender
            or self.days
            or self.status
            or self.project
            or self.unclassified
        )


@dataclass(frozen=True, slots=True)
class ThreadSummary:
    """목록 한 줄: 스레드와 그 안의 메일들(오래된 것부터), 분류 결과(아직 없으면 None)."""

    thread: MailThread
    mails: tuple[Mail, ...]
    classification: ThreadClassification | None = None
    mail_classes: Mapping[str, MailClassification] = field(default_factory=dict)
    handling: Mapping[str, MailHandling] = field(default_factory=dict)  # {mail_id: 기록}

    @property
    def last(self) -> Mail:
        return self.mails[-1]

    def candidate_projects(self, limit: int = 3) -> list[tuple[str, float]]:
        """규칙 후보 프로젝트와 스레드 안 최고 점수, 높은 순 (미분류함의 빠른 지정 버튼)."""
        best: dict[str, float] = {}
        for mc in self.mail_classes.values():
            for c in mc.candidates:
                best[c.project_id] = max(best.get(c.project_id, 0.0), c.score)
        return sorted(best.items(), key=lambda kv: -kv[1])[:limit]

    @property
    def subject(self) -> str:
        return self.last.subject or self.mails[0].subject

    @property
    def statuses(self) -> dict[str, HandlingStatus | None]:
        """{mail_id: 지금 처리 상태} — 보낸 메일·답한 메일은 None."""
        return mail_statuses(self.mails, self.handling)

    @property
    def status(self) -> HandlingStatus | None:
        """스레드 처리 상태 (메일 상태를 모은 것)."""
        return thread_status(self.statuses)

    @property
    def waiting_count(self) -> int:
        return sum(1 for s in self.statuses.values() if s is HandlingStatus.WAITING)

    @property
    def awaiting_reply(self) -> bool:
        return self.status is HandlingStatus.WAITING

    @property
    def has_attachments(self) -> bool:
        return any(not a.inline for m in self.mails for a in m.attachments)

    @property
    def participants(self) -> tuple[str, ...]:
        """보낸 사람들(나 = '나'), 처음 나온 순서."""
        seen: dict[str, None] = {}
        for m in self.mails:
            if m.direction is MailDirection.OUT:
                label = "나"
            elif m.sender is not None:
                label = m.sender.name or m.sender.email
            else:
                label = "(알 수 없음)"
            seen.setdefault(label, None)
        return tuple(seen)


@dataclass(frozen=True, slots=True)
class ThreadPage:
    items: tuple[ThreadSummary, ...]
    filter: MailFilter
    has_more: bool


@dataclass(frozen=True, slots=True)
class MailBody:
    """원문에서 그때그때 읽은 본문 (DB 에 저장하지 않는다). HTML 메일은 글자만."""

    text: str
    truncated: bool = False
    from_html: bool = False

    @property
    def parts(self) -> BodyParts:
        """화면용: 앞부분·접힌 나머지·인용된 이전 메일."""
        return split_body(self.text)


def since(now: datetime, days: int) -> datetime | None:
    return None if days <= 0 else now - timedelta(days=days)
