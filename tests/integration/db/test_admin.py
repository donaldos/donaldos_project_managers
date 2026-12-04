"""DB 관리 어댑터·서비스 — 백업·검사·복원 (임시 SQLite)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from dpm.adapters.db.admin import PRE_RESTORE_PREFIX, SqliteDatabaseAdmin
from dpm.adapters.db.migrations import head_revision
from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import DatabaseError
from dpm.services.maintenance import BACKUP_JOB, LAST_BACKUP_KEY, MaintenanceService
from tests.fakes.clock import DEFAULT_STAMP, FixedClock


@pytest.fixture
def admin(engine: Engine, db_path: Path, snapshot_dir: Path) -> SqliteDatabaseAdmin:
    return SqliteDatabaseAdmin(db_path, snapshot_dir=snapshot_dir)


def put(uow_factory: SqlAlchemyUnitOfWorkFactory, key: str, value: str) -> None:
    with uow_factory() as uow:
        uow.meta.set(key, value)
        uow.commit()


def get(uow_factory: SqlAlchemyUnitOfWorkFactory, key: str) -> str | None:
    with uow_factory() as uow:
        return uow.meta.get(key)


# ---------------------------------------------------------------- 백업


def test_백업은_무결한_사본을_만든다(
    admin: SqliteDatabaseAdmin, uow_factory: SqlAlchemyUnitOfWorkFactory, tmp_path: Path
) -> None:
    put(uow_factory, "note", "백업 전 데이터")
    target = tmp_path / "backups" / "b.db"

    size = admin.backup(target)

    assert size == target.stat().st_size > 0
    assert admin.backup_revision(target) == head_revision()
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT value FROM app_meta").fetchall() == [("백업 전 데이터",)]


def test_같은_이름의_백업_파일은_덮어쓰지_않는다(
    admin: SqliteDatabaseAdmin, tmp_path: Path
) -> None:
    target = tmp_path / "b.db"
    target.write_bytes(b"x")

    with pytest.raises(DatabaseError, match="이미 같은 이름"):
        admin.backup(target)


def test_DB가_없으면_백업할_수_없다(tmp_path: Path) -> None:
    admin = SqliteDatabaseAdmin(tmp_path / "none.db", snapshot_dir=tmp_path / "s")

    with pytest.raises(DatabaseError, match="백업할 DB 가 없습니다"):
        admin.backup(tmp_path / "b.db")


# ---------------------------------------------------------------- 백업 파일 검사


def test_백업_파일이_없으면_오류(admin: SqliteDatabaseAdmin, tmp_path: Path) -> None:
    with pytest.raises(DatabaseError, match="없습니다"):
        admin.backup_revision(tmp_path / "missing.db")


def test_SQLite_파일이_아니면_오류(admin: SqliteDatabaseAdmin, tmp_path: Path) -> None:
    fake = tmp_path / "fake.db"
    fake.write_text("이건 DB 가 아님" * 100, encoding="utf-8")

    with pytest.raises(DatabaseError, match="아닙니다"):
        admin.backup_revision(fake)


def test_다른_SQLite_DB는_오류(admin: SqliteDatabaseAdmin, tmp_path: Path) -> None:
    other = tmp_path / "other.db"
    with sqlite3.connect(other) as conn:
        conn.execute("CREATE TABLE t (x)")

    with pytest.raises(DatabaseError, match="스키마 정보 없음"):
        admin.backup_revision(other)


def test_모르는_스키마_리비전은_오류(admin: SqliteDatabaseAdmin, tmp_path: Path) -> None:
    future = tmp_path / "future.db"
    admin.backup(future)
    with sqlite3.connect(future) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '9999'")

    with pytest.raises(DatabaseError, match="모르는 스키마"):
        admin.backup_revision(future)


# ---------------------------------------------------------------- 복원


def test_복원하면_현재_DB를_남기고_백업_내용으로_바뀐다(
    admin: SqliteDatabaseAdmin,
    engine: Engine,
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    tmp_path: Path,
    clock: FixedClock,
) -> None:
    put(uow_factory, "v", "옛날")
    backup = tmp_path / "b.db"
    admin.backup(backup)
    put(uow_factory, "v", "최근")
    engine.dispose()  # 복원은 DB 를 연 곳이 없을 때 한다

    safety = admin.restore(backup, safety_dir=tmp_path / "pre-restore", now=clock.now())

    assert safety is not None
    assert safety.name == f"{PRE_RESTORE_PREFIX}{DEFAULT_STAMP}-{head_revision()}.db"
    with sqlite3.connect(safety) as conn:
        assert conn.execute("SELECT value FROM app_meta").fetchall() == [("최근",)]
    assert get(uow_factory, "v") == "옛날"


def test_DB가_없던_곳에_복원하면_안전_사본은_없다(
    admin: SqliteDatabaseAdmin, tmp_path: Path, clock: FixedClock
) -> None:
    backup = tmp_path / "b.db"
    admin.backup(backup)
    fresh = SqliteDatabaseAdmin(tmp_path / "new" / "dpm.db", snapshot_dir=tmp_path / "s")

    assert fresh.restore(backup, safety_dir=tmp_path / "pr", now=clock.now()) is None
    assert fresh.backup_revision(fresh.db_path) == head_revision()


def test_잘못된_파일로는_복원하지_않는다(
    admin: SqliteDatabaseAdmin, tmp_path: Path, clock: FixedClock, db_path: Path
) -> None:
    before = db_path.read_bytes()
    bad = tmp_path / "bad.db"
    bad.write_text("x", encoding="utf-8")

    with pytest.raises(DatabaseError):
        admin.restore(bad, safety_dir=tmp_path / "pr", now=clock.now())

    assert db_path.read_bytes() == before
    assert not (tmp_path / "pr").exists()


# ---------------------------------------------------------------- 서비스


def test_백업_서비스는_job_runs와_마지막_백업_시각을_기록한다(
    admin: SqliteDatabaseAdmin,
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    clock: FixedClock,
    tmp_path: Path,
) -> None:
    service = MaintenanceService(
        admin, clock, backup_dir=tmp_path / "backups", uow_factory=lambda: uow_factory
    )

    report = service.backup()

    assert report.path == tmp_path / "backups" / f"dpm-{DEFAULT_STAMP}.db"
    assert Path(report.path).is_file()
    assert get(uow_factory, LAST_BACKUP_KEY) == clock.now().isoformat()
    with uow_factory() as uow:
        [run] = uow.job_runs.recent(job=BACKUP_JOB)
    assert run.ok is True


def test_백업_실패도_job_runs에_남는다(
    admin: SqliteDatabaseAdmin,
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    clock: FixedClock,
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("폴더가 아님", encoding="utf-8")
    service = MaintenanceService(admin, clock, backup_dir=blocker, uow_factory=lambda: uow_factory)

    with pytest.raises(DatabaseError):
        service.backup()

    with uow_factory() as uow:
        [run] = uow.job_runs.recent(job=BACKUP_JOB)
        assert uow.meta.get(LAST_BACKUP_KEY) is None
    assert run.ok is False
    assert "DatabaseError" in run.error


def test_복원_서비스는_복원_후_최신_스키마로_올린다(
    admin: SqliteDatabaseAdmin, engine: Engine, clock: FixedClock, tmp_path: Path
) -> None:
    old = tmp_path / "old.db"
    admin.backup(old)
    engine.dispose()
    service = MaintenanceService(
        admin, clock, backup_dir=tmp_path / "bk", uow_factory=lambda: pytest.fail("열면 안 됨")
    )

    report = service.restore(old)

    assert report.source_revision == head_revision()
    assert report.safety_snapshot is not None
    assert report.migration.to_revision == head_revision()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM job_runs")).scalar() == 0
