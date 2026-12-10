"""메일 처리함 (ADR 0016) — 처리할 받은 메일을 카드 한 장에 모은다.

카드 = 메일 + 지금 처리 상태·기록 + 스레드 프로젝트 + AI 정리 + 할 일 제안.
여기는 읽기만 한다. 카드에서 하는 일(정리·할 일 등록·처리 기록·프로젝트 지정)은
각 서비스(mail_digest·suggestions·mail_handling·mail_classify)가 그대로 맡는다.
"""

from __future__ import annotations

from dataclasses import dataclass

from dpm.domain.mail_digest import MailDigest
from dpm.domain.mail_handling import HandlingStatus, MailHandling
from dpm.domain.mail_store import Mail
from dpm.domain.suggestions import Suggestion, SuggestionKind
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory

PAGE = 30  # 한 화면의 카드 수 — 처리하면 빠지므로 쪽 나누기 대신 '남은 수' 만 보여 준다


@dataclass(frozen=True, slots=True)
class InboxCard:
    mail: Mail
    status: HandlingStatus  # 응답 대기 또는 검토 중
    handling: MailHandling | None  # 마지막 처리 기록 (없으면 기록 전)
    project_id: str | None  # 스레드의 지금 분류 (사람의 지정 포함)
    digest: MailDigest | None
    suggestions: tuple[Suggestion, ...]  # 이 메일의 할 일 제안, 모든 상태

    @property
    def pending(self) -> tuple[Suggestion, ...]:
        return tuple(s for s in self.suggestions if s.pending)

    @property
    def decided(self) -> tuple[Suggestion, ...]:
        return tuple(s for s in self.suggestions if not s.pending)


class InboxService:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    def cards(self, *, limit: int = PAGE) -> tuple[list[InboxCard], int]:
        """(카드, 처리함 전체 수). 응답 대기 먼저, 최근 메일부터."""
        with self._uow_factory() as uow:
            found = uow.mails.open_mails(limit=limit)
            return [_card(uow, m, s) for m, s in found], uow.mails.count_open()

    def card(self, mail_id: str) -> InboxCard | None:
        """한 장 다시 그리기 — 처리함에서 빠졌으면(완료·업무 아님·답함) None."""
        with self._uow_factory() as uow:
            found = uow.mails.open_mails(limit=1, mail_id=mail_id)
            return _card(uow, *found[0]) if found else None

    def count(self) -> int:
        with self._uow_factory() as uow:
            return uow.mails.count_open()


def _card(uow: UnitOfWork, mail: Mail, status: HandlingStatus) -> InboxCard:
    classification = uow.classifications.of_thread(mail.thread_id)
    return InboxCard(
        mail=mail,
        status=status,
        handling=uow.handling.get(mail.id),
        project_id=classification.project_id if classification else None,
        digest=uow.digests.get(mail.id),
        suggestions=tuple(uow.suggestions.of_mail(mail.id, SuggestionKind.TODO)),
    )
