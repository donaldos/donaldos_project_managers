"""doctor 점검 항목 (읽기 전용) — 설정, 폴더, DB, keyring."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from keyring.backends import fail
from sqlalchemy import Engine

from dpm.adapters.db.health import DatabaseCheck
from dpm.adapters.db.migrations import alembic_config, current_revision, head_revision
from dpm.adapters.secrets.health import KeyringCheck
from dpm.adapters.system import ConfigCheck, WritableDirCheck
from dpm.domain.health import CheckStatus
from tests.fakes.keyring_backend import BrokenKeyring, MemoryKeyring, keyring_backend

# ---------------------------------------------------------------- DB


def test_DB가_없으면_경고(tmp_path: Path) -> None:
    result = DatabaseCheck(tmp_path / "dpm.db").run()

    assert result.status is CheckStatus.WARN
    assert "아직 없음" in result.detail
    assert not (tmp_path / "dpm.db").exists()  # 점검이 DB 를 만들지 않음


def test_최신_DB는_정상(engine: Engine, db_path: Path) -> None:
    engine.dispose()

    result = DatabaseCheck(db_path).run()

    assert result.status is CheckStatus.OK
    assert head_revision() in result.detail
    assert "WAL" in result.detail


def test_최신이_아니면_경고하고_마이그레이션하지_않는다(engine: Engine, db_path: Path) -> None:
    from alembic import command

    with engine.begin() as conn:
        command.downgrade(alembic_config(conn), "base")
    engine.dispose()

    result = DatabaseCheck(db_path).run()

    assert result.status is CheckStatus.WARN
    assert result.hint == "dpm migrate"
    assert current_revision(engine) is None


def test_모르는_리비전이면_실패(engine: Engine, db_path: Path) -> None:
    engine.dispose()
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '9999'")

    result = DatabaseCheck(db_path).run()

    assert result.status is CheckStatus.FAIL
    assert "모르는 스키마" in result.detail


def test_DB_파일이_아니면_실패(tmp_path: Path) -> None:
    path = tmp_path / "dpm.db"
    path.write_text("손상된 파일" * 500, encoding="utf-8")

    assert DatabaseCheck(path).run().status is CheckStatus.FAIL


# ---------------------------------------------------------------- keyring


def test_keyring_사용_가능하면_정상() -> None:
    backend = MemoryKeyring()
    with keyring_backend(backend):
        result = KeyringCheck().run()

    assert result.status is CheckStatus.OK
    assert "MemoryKeyring" in result.detail
    assert backend.store == {}  # 아무것도 저장하지 않음


def test_keyring_저장소가_없으면_실패() -> None:
    with keyring_backend(fail.Keyring()):
        result = KeyringCheck().run()

    assert result.status is CheckStatus.FAIL
    assert "Windows" in result.hint


def test_keyring_읽기_오류는_실패() -> None:
    with keyring_backend(BrokenKeyring()):
        result = KeyringCheck().run()

    assert result.status is CheckStatus.FAIL
    assert "TOPSECRET" not in result.detail


# ---------------------------------------------------------------- 설정·폴더


def test_설정_파일_점검(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    missing = ConfigCheck(path).run()
    path.write_text("[server]\nport = 80\n", encoding="utf-8")
    invalid = ConfigCheck(path).run()
    path.write_text("[server]\nport = 8765\n", encoding="utf-8")
    ok = ConfigCheck(path).run()

    assert (missing.status, missing.hint) == (CheckStatus.FAIL, "dpm init")
    assert invalid.status is CheckStatus.FAIL
    assert "port" in invalid.detail
    assert ok.status is CheckStatus.OK


def test_쓸_수_있는_폴더(tmp_path: Path) -> None:
    existing = WritableDirCheck("데이터 폴더", tmp_path).run()
    later = WritableDirCheck("데이터 폴더", tmp_path / "a" / "b").run()

    assert existing.status is CheckStatus.OK
    assert later.status is CheckStatus.OK
    assert "처음 사용할 때 생성" in later.detail
    assert not (tmp_path / "a").exists()
    assert list(tmp_path.iterdir()) == []  # 확인용 파일을 남기지 않음


def test_쓸_수_없는_폴더는_실패(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")

    result = WritableDirCheck("데이터 폴더", blocker / "sub").run()

    assert result.status is CheckStatus.FAIL
