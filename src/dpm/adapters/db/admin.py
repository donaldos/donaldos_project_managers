"""SQLite DB 관리: 마이그레이션·백업·복원 (`ports.maintenance.DatabaseAdmin`)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from alembic.script import ScriptDirectory

from dpm.adapters.db.engine import create_sqlite_engine
from dpm.adapters.db.migrations import alembic_config, snapshot, upgrade_to_head
from dpm.core.errors import DatabaseError
from dpm.domain.maintenance import MigrationReport

PRE_RESTORE_PREFIX = "dpm-pre-restore-"


def known_revisions() -> set[str]:
    script = ScriptDirectory.from_config(alembic_config())
    return {rev.revision for rev in script.walk_revisions()}


def read_revision(path: Path) -> str | None:
    """읽기 전용으로 열어 alembic 리비전을 읽는다. 테이블이 없으면 None."""
    uri = f"{path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
        ).fetchone()
        if not has_table:
            return None
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        return None if row is None else str(row[0])


def integrity_ok(path: Path) -> bool:
    uri = f"{path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row == ("ok",))


def _copy_database(source: Path, target: Path) -> None:
    """SQLite 백업 API — 열려 있는 DB 도 일관되게, WAL 내용까지 복사한다."""
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


class SqliteDatabaseAdmin:
    def __init__(self, db_path: Path, *, snapshot_dir: Path) -> None:
        self._db_path = db_path
        self._snapshot_dir = snapshot_dir

    @property
    def db_path(self) -> Path:
        return self._db_path

    def exists(self) -> bool:
        return self._db_path.is_file()

    def migrate(self, *, now: datetime) -> MigrationReport:
        engine = create_sqlite_engine(self._db_path)
        try:
            return upgrade_to_head(engine, snapshot_dir=self._snapshot_dir, now=now)
        finally:
            engine.dispose()

    def backup(self, target: Path) -> int:
        if not self.exists():
            raise DatabaseError(f"백업할 DB 가 없습니다: {self._db_path}")
        if target.exists():
            raise DatabaseError(f"이미 같은 이름의 파일이 있습니다: {target}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_database(self._db_path, target)
            if not integrity_ok(target):
                target.unlink(missing_ok=True)
                raise DatabaseError(f"백업 무결성 검사 실패: {target}")
            return target.stat().st_size
        except (OSError, sqlite3.Error) as exc:
            raise DatabaseError(f"백업 실패: {exc}") from exc

    def backup_revision(self, source: Path) -> str:
        if not source.is_file():
            raise DatabaseError(f"백업 파일이 없습니다: {source}")
        try:
            if not integrity_ok(source):
                raise DatabaseError(f"손상된 백업 파일입니다: {source}")
            revision = read_revision(source)
        except sqlite3.Error as exc:
            raise DatabaseError(f"DPM 백업 파일이 아닙니다: {source} ({exc})") from exc
        if revision is None:
            raise DatabaseError(f"DPM 백업 파일이 아닙니다 (스키마 정보 없음): {source}")
        if revision not in known_revisions():
            raise DatabaseError(
                f"이 버전의 dpm 이 모르는 스키마입니다 ({revision}). "
                "dpm 을 업데이트한 뒤 복원하세요."
            )
        return revision

    def restore(self, source: Path, *, safety_dir: Path, now: datetime) -> Path | None:
        self.backup_revision(source)
        safety: Path | None = None
        try:
            if self.exists():
                label = read_revision(self._db_path) or "base"
                safety = snapshot(
                    self._db_path, safety_dir, now=now, label=label, prefix=PRE_RESTORE_PREFIX
                )
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            _copy_database(source, self._db_path)
        except (OSError, sqlite3.Error) as exc:
            raise DatabaseError(f"복원 실패: {exc}") from exc
        return safety
