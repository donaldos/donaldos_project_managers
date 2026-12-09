"""메일 처리 기록 (ADR 0013) — 받은 메일 한 통마다 응답 대기·검토 중·완료와 완료 방법·메모를 남긴다.

기록과 변경 이력(audit_log)은 같은 트랜잭션에 쓴다. 메일함에는 아무것도 하지 않는다.
"""

from __future__ import annotations

import logging

from dpm.core.errors import NotFoundError
from dpm.domain.audit import AuditAction, AuditEntry
from dpm.domain.errors import InvalidStateError
from dpm.domain.mail_handling import MailHandling
from dpm.domain.mail_store import Mail, MailDirection
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change

log = logging.getLogger(__name__)


class MailHandlingService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def record(
        self, mail_id: str, *, status: str, method: str = "", note: str = ""
    ) -> tuple[MailHandling, str]:
        """받은 메일의 처리 상태를 기록한다. (기록, 메일의 스레드 id)."""
        now = self._clock.now()
        after = MailHandling.record(mail_id, status=status, method=method, note=note, now=now)
        with self._uow_factory() as uow:
            mail = _require_mail(uow, mail_id)
            if mail.direction is not MailDirection.IN:
                raise InvalidStateError("처리 기록은 받은 메일에만 남길 수 있습니다")
            before = uow.handling.get(mail_id)
            uow.handling.save(after)
            if before is None:
                record_change(uow.audit, AuditAction.CREATED, after=after, at=now)
            else:
                record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        log.info("메일 처리 기록", extra={"mail_id": mail_id, "status": after.status.value})
        return after, mail.thread_id

    def history(self, thread_id: str) -> dict[str, list[AuditEntry]]:
        """스레드 안 메일마다 처리 이력 {mail_id: 최근 것부터}. 이력이 없는 메일은 빠진다."""
        with self._uow_factory() as uow:
            mails = uow.mails.in_thread(thread_id)
            entries = {m.id: uow.audit.list_for(MailHandling.AUDIT_ENTITY, m.id) for m in mails}
        return {mid: list(reversed(e)) for mid, e in entries.items() if e}


def _require_mail(uow: UnitOfWork, mail_id: str) -> Mail:
    try:
        return uow.mails.get(mail_id)
    except LookupError as exc:
        raise NotFoundError("메일을 찾을 수 없습니다") from exc
