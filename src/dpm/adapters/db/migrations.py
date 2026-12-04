"""스키마 마이그레이션 실행 (Alembic) + 마이그레이션 전 자동 스냅샷.

규칙: 적용할 마이그레이션이 있고 DB 에 테이블이 하나라도 있으면, 먼저 스냅샷을 만든다.
스냅샷이 실패하면 마이그레이션도 하지 않는다.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, inspect
from sqlalchemy.exc import SQLAlchemyError

from dpm.core.clock import file_stamp
from dpm.core.errors import MigrationError
from dpm.domain.maintenance import MigrationReport

log = logging.getLogger(__name__)

ALEMBIC_DIR = Path(__file__).resolve().parent / "alembic"
SNAPSHOT_PREFIX = "dpm-pre-migrate-"
DEFAULT_KEEP = 10


def alembic_config(connection: Connection | None = None) -> Config:
    """패키지에 포함된 alembic 스크립트를 가리키는 설정. connection 을 주면 그 연결로 실행한다."""
    cfg = Config()
    # configparser 보간 때문에 경로의 % 는 %% 로 (Windows 사용자 폴더 이름 대비)
    cfg.set_main_option("script_location", str(ALEMBIC_DIR).replace("%", "%%"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def head_revision() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise MigrationError("마이그레이션 스크립트가 없습니다")
    return head


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def _has_tables(engine: Engine) -> bool:
    return bool(inspect(engine).get_table_names())


def snapshot(
    db_path: Path,
    snapshot_dir: Path,
    *,
    now: datetime,
    label: str,
    prefix: str = SNAPSHOT_PREFIX,
) -> Path:
    """SQLite 백업 API 로 일관된 사본을 만든다 (WAL 내용 포함)."""
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    target = snapshot_dir / f"{prefix}{file_stamp(now)}-{label}.db"
    src = sqlite3.connect(db_path)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return target


def prune_snapshots(snapshot_dir: Path, keep: int) -> list[Path]:
    """오래된 마이그레이션 전 스냅샷을 지우고, 지운 목록을 돌려준다."""
    files = sorted(snapshot_dir.glob(f"{SNAPSHOT_PREFIX}*.db"), key=lambda p: p.name)
    removed = files[:-keep] if keep > 0 else files
    for p in removed:
        p.unlink()
    return removed


def upgrade_to_head(
    engine: Engine,
    *,
    snapshot_dir: Path,
    now: datetime,
    keep: int = DEFAULT_KEEP,
) -> MigrationReport:
    """DB 를 최신 스키마로 올린다. 스냅샷은 실제로 마이그레이션할 때만 만든다."""
    db_path = Path(engine.url.database or "")
    try:
        head = head_revision()
        current = current_revision(engine)
        if current == head:
            return MigrationReport(from_revision=current, to_revision=head)

        snap: Path | None = None
        if _has_tables(engine):  # 새 DB 는 지킬 것이 없다
            try:
                snap = snapshot(db_path, snapshot_dir, now=now, label=current or "base")
            except (OSError, sqlite3.Error) as exc:
                raise MigrationError(
                    f"마이그레이션 전 스냅샷 실패 — 마이그레이션하지 않았습니다: {exc}"
                ) from exc
            prune_snapshots(snapshot_dir, keep)
            log.info("마이그레이션 전 스냅샷", extra={"snapshot": str(snap)})

        with engine.begin() as conn:
            command.upgrade(alembic_config(conn), "head")
        log.info("마이그레이션 완료", extra={"from_revision": current, "to_revision": head})
        return MigrationReport(from_revision=current, to_revision=head, snapshot=snap)
    except SQLAlchemyError as exc:
        raise MigrationError(f"마이그레이션 실패: {type(exc).__name__}: {exc}") from exc
