"""메일 목록·스레드·원문 보기 (2-8). 읽기만 한다.

본문은 DB 에 없으므로 볼 때마다 원문(메일 소스)에서 읽는다 (데이터 원칙 3, ADR 0009).
"""

from __future__ import annotations

from collections.abc import Sequence

from dpm.core.errors import MailSourceError, NotFoundError
from dpm.domain.mail_query import PAGE_SIZE, MailBody, MailFilter, ThreadPage, ThreadSummary, since
from dpm.domain.mail_store import Mail
from dpm.ports.clock import Clock
from dpm.ports.mail import MailSource
from dpm.ports.uow import UnitOfWorkFactory


class MailQueryService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, sources: Sequence[MailSource]
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._sources = {s.name: s for s in sources}

    def threads(self, filter: MailFilter) -> ThreadPage:
        with self._uow_factory() as uow:
            items, more = uow.mails.find_threads(
                filter, since=since(self._clock.now(), filter.days), limit=PAGE_SIZE
            )
        return ThreadPage(tuple(items), filter, more)

    def thread(self, thread_id: str) -> ThreadSummary:
        with self._uow_factory() as uow:
            try:
                thread = uow.mails.get_thread(thread_id)
            except LookupError as exc:
                raise NotFoundError("메일 스레드를 찾을 수 없습니다") from exc
            mails = uow.mails.in_thread(thread_id)
        if not mails:
            raise NotFoundError("메일 스레드를 찾을 수 없습니다")
        return ThreadSummary(thread, tuple(mails))

    def total(self) -> int:
        with self._uow_factory() as uow:
            return uow.mails.count()

    def mail(self, mail_id: str) -> Mail:
        with self._uow_factory() as uow:
            try:
                return uow.mails.get(mail_id)
            except LookupError as exc:
                raise NotFoundError("메일을 찾을 수 없습니다") from exc

    def body(self, mail_id: str) -> MailBody:
        mail = self.mail(mail_id)
        return self._source(mail).body(mail.source_ref)

    def original(self, mail_id: str) -> tuple[str, bytes]:
        """(내려받을 파일 이름, eml 원문)."""
        mail = self.mail(mail_id)
        data = self._source(mail).original(mail.source_ref)
        name = mail.source_ref.rsplit("/", 1)[-1] or "mail.eml"
        return name, data

    def _source(self, mail: Mail) -> MailSource:
        source = self._sources.get(mail.account)
        if source is None:
            raise MailSourceError(
                f"메일 계정 '{mail.account}' 이(가) 설정에 없어 원문을 열 수 없습니다"
            )
        return source
