"""변경 이력 기록·조회 — 모든 엔티티 서비스가 같은 방식으로 쓴다.

기록은 변경과 **같은 UoW(트랜잭션)** 안에서 한다. 변경이 되돌려지면 이력도 함께 되돌려진다::

    with self._uow_factory() as uow:
        before = ...                      # 바꾸기 전 엔티티
        after = before.edit(fields, now=now)
        uow.projects.update(after)
        record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
        uow.commit()

엔티티 쪽 준비는 `dpm.domain.audit.Auditable` (AUDIT_ENTITY + audit_fields) 두 가지뿐이다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from dpm.domain.audit import Auditable, AuditAction, AuditEntry, field_diff
from dpm.ports.repositories import AuditLogRepository
from dpm.ports.uow import UnitOfWorkFactory

RECENT_LIMIT = 100


def record_change(
    log: AuditLogRepository,
    action: AuditAction,
    *,
    before: Auditable | None = None,
    after: Auditable | None = None,
    at: datetime,
) -> AuditEntry | None:
    """변경 한 건을 기록한다. 바뀐 필드가 없는 수정은 기록하지 않고 None 을 돌려준다.

    - CREATED: after 만 / DELETED: before 만 / 나머지: 둘 다
    """
    _check_args(action, before, after)
    subject = after if after is not None else before
    assert subject is not None  # _check_args 가 보장
    diff = field_diff(
        before.audit_fields() if before is not None else None,
        after.audit_fields() if after is not None else None,
    )
    if not diff and action is AuditAction.UPDATED:
        return None
    return log.add(
        AuditEntry(
            entity=subject.AUDIT_ENTITY,
            entity_id=subject.id,
            action=action.value,
            at=at,
            diff=diff,
        )
    )


def _check_args(action: AuditAction, before: Auditable | None, after: Auditable | None) -> None:
    need_before = action is not AuditAction.CREATED
    need_after = action is not AuditAction.DELETED
    if (before is not None) != need_before or (after is not None) != need_after:
        raise ValueError(f"{action.value}: before/after 인자가 맞지 않습니다")
    same = (
        before is None
        or after is None
        or ((before.AUDIT_ENTITY, before.id) == (after.AUDIT_ENTITY, after.id))
    )
    if not same:
        raise ValueError("before 와 after 는 같은 엔티티여야 합니다")


class AuditService:
    """변경 이력 조회 (화면용)."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    def history(self, entity: str, entity_id: str) -> list[AuditEntry]:
        """엔티티 하나의 이력, 최근 순."""
        with self._uow_factory() as uow:
            entries = uow.audit.list_for(entity, entity_id)
        return list(reversed(entries))

    def history_of(self, entity_id: str, entities: Iterable[str]) -> list[AuditEntry]:
        """같은 id 로 묶인 여러 이력(예: 프로젝트 + 프로젝트 멤버)을 합쳐 최근 순으로."""
        with self._uow_factory() as uow:
            entries = [e for entity in entities for e in uow.audit.list_for(entity, entity_id)]
        return sorted(entries, key=lambda e: (e.at, e.id or 0), reverse=True)

    def recent(self, *, limit: int = RECENT_LIMIT, entity: str | None = None) -> list[AuditEntry]:
        with self._uow_factory() as uow:
            return uow.audit.recent(limit=limit, entity=entity)
