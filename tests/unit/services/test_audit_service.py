"""변경 이력 공통 장치 — record_change 규칙과 조회."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dpm.domain.audit import AuditAction
from dpm.domain.organizations import Organization, OrganizationDraft
from dpm.services.audit import AuditService, record_change
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryAudit, MemoryStore, MemoryUnitOfWorkFactory

NOW = FixedClock().now()


def org(id: str = "o1", name: str = "ACME") -> Organization:
    return Organization.create(id=id, fields=OrganizationDraft(name=name).validate(), now=NOW)


def test_바뀐_것이_없는_수정은_기록하지_않는다() -> None:
    log = MemoryAudit(MemoryStore())
    before = org()

    assert record_change(log, AuditAction.UPDATED, before=before, after=before, at=NOW) is None
    assert log.recent() == []


@pytest.mark.parametrize(
    ("action", "before", "after"),
    [
        (AuditAction.CREATED, True, True),
        (AuditAction.CREATED, False, False),
        (AuditAction.DELETED, False, True),
        (AuditAction.UPDATED, True, False),
    ],
)
def test_동작에_맞지_않는_인자는_거부(action: AuditAction, before: bool, after: bool) -> None:
    log = MemoryAudit(MemoryStore())
    with pytest.raises(ValueError):
        record_change(
            log, action, before=org() if before else None, after=org() if after else None, at=NOW
        )


def test_다른_엔티티끼리는_비교하지_않는다() -> None:
    with pytest.raises(ValueError, match="같은 엔티티"):
        record_change(
            MemoryAudit(MemoryStore()),
            AuditAction.UPDATED,
            before=org("o1"),
            after=org("o2"),
            at=NOW,
        )


def test_조회는_최근_순() -> None:
    uow = MemoryUnitOfWorkFactory()
    clock = FixedClock()
    with uow() as u:
        a = org("o1")
        record_change(u.audit, AuditAction.CREATED, after=a, at=clock.now())
        b = replace(a, name="ACME2")
        record_change(u.audit, AuditAction.UPDATED, before=a, after=b, at=clock.advance(hours=1))
        record_change(u.audit, AuditAction.CREATED, after=org("o2"), at=clock.advance(hours=1))
        u.commit()

    svc = AuditService(uow)

    assert [e.action for e in svc.history("organization", "o1")] == ["updated", "created"]
    assert [e.entity_id for e in svc.recent()] == ["o2", "o1", "o1"]
    assert [e.entity_id for e in svc.recent(limit=1)] == ["o2"]
