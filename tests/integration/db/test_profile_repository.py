"""내 프로필 Sql 리포지토리 — app_meta JSON 왕복, 트랜잭션."""

from __future__ import annotations

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.domain.profile import Profile
from tests.fakes.clock import FixedClock


def test_저장_전에는_없고_저장하면_그대로_읽힌다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    profile = Profile(
        name="홍길동",
        emails=("me@a.com", "alias@a.com"),
        signature='홍길동 드림\n"따옴표"',
        updated_at=clock.now(),
    )
    with uow_factory() as uow:
        assert uow.profile.get() is None
        uow.profile.save(profile)
        uow.commit()

    with uow_factory() as uow:
        assert uow.profile.get() == profile


def test_commit_하지_않으면_저장되지_않는다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    with uow_factory() as uow:
        uow.profile.save(Profile(name="나", updated_at=clock.now()))

    with uow_factory() as uow:
        assert uow.profile.get() is None


def test_저장_시각_없는_프로필은_거부(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with uow_factory() as uow, pytest.raises(ValueError):
        uow.profile.save(Profile(name="나"))
