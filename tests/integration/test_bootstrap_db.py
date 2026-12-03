"""bootstrap.Container 의 DB 조립 — 설정의 data_dir 에 DB 를 만들고 최신 스키마로 올린다."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from dpm.bootstrap import PRE_MIGRATE_DIRNAME, Container
from dpm.core.config import PathsConfig, Settings
from dpm.domain.jobs import JobRun
from tests.fakes.clock import FixedClock


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(paths=PathsConfig(data_dir=tmp_path / "data"))


@pytest.fixture
def container(settings: Settings) -> Iterator[Container]:
    c = Container(settings=settings, clock=FixedClock())
    yield c
    c.close()


def test_처음_요청할_때_DB를_만들고_마이그레이션한다(
    container: Container, settings: Settings
) -> None:
    assert not settings.db_path.exists()

    factory = container.uow_factory()
    with factory() as uow:
        run = uow.job_runs.add(JobRun(job="smoke", started_at=FixedClock().now()))
        uow.commit()

    assert settings.db_path == settings.data_dir / "dpm.db"
    assert settings.db_path.is_file()
    assert run.id is not None
    assert container.uow_factory() is factory  # 한 번만 조립


def test_다시_열어도_스냅샷을_만들지_않는다(settings: Settings) -> None:
    for _ in range(2):
        c = Container(settings=settings, clock=FixedClock())
        c.uow_factory()
        c.close()

    assert not (settings.backup_dir / PRE_MIGRATE_DIRNAME).exists()


def test_비밀값만_쓰면_DB를_열지_않는다(container: Container, settings: Settings) -> None:
    container.secret_store()

    assert not settings.db_path.exists()
