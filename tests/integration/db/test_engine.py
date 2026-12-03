"""SQLite 엔진 설정 (WAL 등)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, text

from dpm.adapters.db.engine import BUSY_TIMEOUT_MS, create_sqlite_engine


def pragma(engine: Engine, name: str) -> object:
    with engine.connect() as conn:
        return conn.execute(text(f"PRAGMA {name}")).scalar()


def test_WAL_외래키_busy_timeout이_켜진다(raw_engine: Engine) -> None:
    assert pragma(raw_engine, "journal_mode") == "wal"
    assert pragma(raw_engine, "foreign_keys") == 1
    assert pragma(raw_engine, "busy_timeout") == BUSY_TIMEOUT_MS
    assert pragma(raw_engine, "synchronous") == 1  # NORMAL


def test_없는_폴더와_한글_공백_경로도_만든다(tmp_path: Path) -> None:
    path = tmp_path / "내 문서" / "업무 DB" / "dpm.db"

    engine = create_sqlite_engine(path)
    try:
        assert pragma(engine, "journal_mode") == "wal"
    finally:
        engine.dispose()

    assert path.is_file()
