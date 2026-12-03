"""DB 점검 (읽기 전용 — 마이그레이션하지 않는다)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from dpm.adapters.db.admin import integrity_ok, known_revisions, read_revision
from dpm.adapters.db.migrations import head_revision
from dpm.domain.health import CheckResult, CheckStatus


class DatabaseCheck:
    name = "DB"

    def __init__(self, db_path: Path) -> None:
        self._path = db_path

    def run(self) -> CheckResult:
        path = self._path
        if not path.exists():
            return CheckResult(
                self.name,
                CheckStatus.WARN,
                f"아직 없음: {path}",
                "dpm serve 또는 dpm migrate 로 생성",
            )
        try:
            if not integrity_ok(path):
                return CheckResult(
                    self.name,
                    CheckStatus.FAIL,
                    f"무결성 검사 실패: {path}",
                    "dpm restore 로 백업 복원",
                )
            revision = read_revision(path)
            journal = _journal_mode(path)
        except sqlite3.Error as exc:
            return CheckResult(self.name, CheckStatus.FAIL, f"열 수 없음: {path} ({exc})")

        head = head_revision()
        where = f"{path} · 스키마 {revision or '없음'} · {journal}"
        if revision == head:
            return CheckResult(self.name, CheckStatus.OK, where)
        if revision is not None and revision not in known_revisions():
            return CheckResult(
                self.name, CheckStatus.FAIL, f"{where} — 이 버전이 모르는 스키마", "dpm 을 업데이트"
            )
        return CheckResult(
            self.name, CheckStatus.WARN, f"{where} — 최신({head})이 아님", "dpm migrate"
        )


def _journal_mode(path: Path) -> str:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        return str(conn.execute("PRAGMA journal_mode").fetchone()[0]).upper()
