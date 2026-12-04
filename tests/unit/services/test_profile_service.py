"""ProfileService — 설정 초기값 → 첫 저장 → 수정 이력, 내 주소 판별."""

from __future__ import annotations

import pytest

from dpm.domain.profile import Profile, ProfileDraft
from dpm.services.profile import ProfileService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


@pytest.fixture
def uow() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def svc(uow: MemoryUnitOfWorkFactory) -> ProfileService:
    seed = Profile.seed("설정 이름", ["seed@a.com"])
    return ProfileService(uow, FixedClock(), seed=seed)


def test_저장_전에는_설정_초기값(svc: ProfileService, uow: MemoryUnitOfWorkFactory) -> None:
    profile = svc.get()

    assert (profile.name, profile.emails, profile.saved) == ("설정 이름", ("seed@a.com",), False)
    assert svc.is_mine("SEED@a.com")
    assert uow.store.audit == []


def test_첫_저장은_생성_이력_이후는_바뀐_것만(
    svc: ProfileService, uow: MemoryUnitOfWorkFactory
) -> None:
    first = svc.save(ProfileDraft(name="설정 이름", emails="seed@a.com"))
    assert first.saved
    assert [e.action for e in uow.store.audit] == ["created"]  # 초기값과 같아도 저장 기록

    svc.save(ProfileDraft(name="설정 이름", emails="seed@a.com"))  # 바뀐 것 없음
    assert len(uow.store.audit) == 1

    svc.save(ProfileDraft(name="새 이름", emails="new@a.com\nseed@a.com", signature="서명"))
    last = uow.store.audit[-1]
    assert (last.entity, last.entity_id, last.action) == ("profile", "me", "updated")
    assert last.diff == {
        "name": ["설정 이름", "새 이름"],
        "emails": [["seed@a.com"], ["new@a.com", "seed@a.com"]],
        "signature": ["", "서명"],
    }


def test_저장하면_설정_초기값은_더_이상_쓰지_않는다(svc: ProfileService) -> None:
    svc.save(ProfileDraft(name="나", emails="me@b.com"))

    assert svc.get().name == "나"
    assert svc.is_mine("me@b.com")
    assert not svc.is_mine("seed@a.com")
