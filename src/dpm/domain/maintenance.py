"""DB 유지보수(마이그레이션·백업·복원) 결과."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath


@dataclass(frozen=True, slots=True)
class MigrationReport:
    from_revision: str | None  # None = 빈 DB
    to_revision: str
    snapshot: PurePath | None = None  # 마이그레이션 전 스냅샷 (만들었을 때만)

    @property
    def changed(self) -> bool:
        return self.from_revision != self.to_revision


@dataclass(frozen=True, slots=True)
class BackupReport:
    path: PurePath
    size_bytes: int
    at: datetime


@dataclass(frozen=True, slots=True)
class RestoreReport:
    source: PurePath
    source_revision: str
    safety_snapshot: PurePath | None  # 복원 전 현재 DB 사본 (DB 가 있었을 때만)
    migration: MigrationReport
