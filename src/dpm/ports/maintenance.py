"""DB 관리 포트."""

from datetime import datetime
from pathlib import Path
from typing import Protocol

from dpm.domain.maintenance import MigrationReport


class DatabaseAdmin(Protocol):
    """구현은 실패를 `DatabaseError`/`MigrationError` 로 올린다."""

    @property
    def db_path(self) -> Path: ...

    def exists(self) -> bool: ...

    def migrate(self, *, now: datetime) -> MigrationReport:
        """최신 스키마로 올린다 (필요하면 먼저 스냅샷)."""
        ...

    def backup(self, target: Path) -> int:
        """일관된 사본을 만들고 무결성을 확인한다. 파일 크기를 돌려준다."""
        ...

    def backup_revision(self, source: Path) -> str:
        """백업 파일을 검사하고 스키마 리비전을 돌려준다. 복원할 수 없는 파일이면 오류."""
        ...

    def restore(self, source: Path, *, safety_dir: Path, now: datetime) -> Path | None:
        """현재 DB 를 safety_dir 에 남기고 source 로 바꾼다. 남긴 사본 경로를 돌려준다."""
        ...
