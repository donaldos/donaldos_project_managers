"""DB 통합 테스트 공용 fixture — 매 테스트마다 임시 폴더에 새 SQLite 파일."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from dpm.adapters.db.engine import create_sqlite_engine
from dpm.adapters.db.migrations import upgrade_to_head
from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from tests.fakes.clock import FixedClock


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "dpm.db"


@pytest.fixture
def snapshot_dir(tmp_path: Path) -> Path:
    return tmp_path / "backups" / "pre-migrate"


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def raw_engine(db_path: Path) -> Iterator[Engine]:
    """마이그레이션하지 않은 엔진."""
    engine = create_sqlite_engine(db_path)
    yield engine
    engine.dispose()


@pytest.fixture
def engine(raw_engine: Engine, snapshot_dir: Path, clock: FixedClock) -> Engine:
    """최신 스키마로 올린 엔진."""
    upgrade_to_head(raw_engine, snapshot_dir=snapshot_dir, now=clock.now())
    return raw_engine


@pytest.fixture
def uow_factory(engine: Engine) -> SqlAlchemyUnitOfWorkFactory:
    return SqlAlchemyUnitOfWorkFactory(engine)
