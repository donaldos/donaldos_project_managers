"""메일 스레드 처리 기록 (ADR 0013) — 응답 대기·검토 중·완료와 완료 방법·메모를 남긴다.

기록과 변경 이력(audit_log)은 같은 트랜잭션에 쓴다. 메일함에는 아무것도 하지 않는다.
"""

from __future__ import annotations

import logging

from dpm.core.errors import NotFoundError
from dpm.domain.audit import AuditAction, AuditEntry
from dpm.domain.mail_handling import ThreadHandling
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.audit import record_change

log = logging.getLogger(__name__)


class MailHandlingService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def record(
        self, thread_id: str, *, status: str, method: str = "", note: str = ""
    ) -> ThreadHandling:
        """처리 상태를 기록한다. 같은 내용을 다시 저장해도 기록 시각은 새로 바뀐다."""
        now = self._clock.now()
        after = ThreadHandling.record(thread_id, status=status, method=method, note=note, now=now)
        with self._uow_factory() as uow:
            try:
                uow.mails.get_thread(thread_id)
            except LookupError as exc:
                raise NotFoundError("메일 스레드를 찾을 수 없습니다") from exc
            before = uow.handling.get(thread_id)
            uow.handling.save(after)
            if before is None:
                record_change(uow.audit, AuditAction.CREATED, after=after, at=now)
            else:
                record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        log.info("메일 처리 기록", extra={"thread_id": thread_id, "status": after.status.value})
        return after

    def history(self, thread_id: str) -> list[AuditEntry]:
        """처리 기록 이력, 최근 것부터."""
        with self._uow_factory() as uow:
            entries = uow.audit.list_for(ThreadHandling.AUDIT_ENTITY, thread_id)
        return list(reversed(entries))
