"""DB 유지보수 유스케이스: migrate, backup, restore."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from dpm.core.clock import file_stamp
from dpm.domain.maintenance import BackupReport, MigrationReport, RestoreReport
from dpm.ports.clock import Clock
from dpm.ports.maintenance import DatabaseAdmin
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.jobs import JobRecorder

LAST_BACKUP_KEY = "last_backup_at"
BACKUP_JOB = "backup"
PRE_RESTORE_DIRNAME = "pre-restore"


class MaintenanceService:
    def __init__(
        self,
        admin: DatabaseAdmin,
        clock: Clock,
        *,
        backup_dir: Path,
        uow_factory: Callable[[], UnitOfWorkFactory],
    ) -> None:
        # uow_factory 는 DB 를 여는 비용이 있어 필요할 때 받는다 (복원은 DB 를 열기 전에 해야 함)
        self._admin = admin
        self._clock = clock
        self._backup_dir = backup_dir
        self._uow_factory = uow_factory

    @property
    def db_path(self) -> Path:
        return self._admin.db_path

    def migrate(self) -> MigrationReport:
        return self._admin.migrate(now=self._clock.now())

    def backup(self, dest_dir: Path | None = None) -> BackupReport:
        """DB 사본을 만들고 job_runs 와 app_meta(마지막 백업 시각)에 기록한다."""
        uow_factory = self._uow_factory()  # 기록할 테이블이 준비된(마이그레이션된) DB
        recorder = JobRecorder(uow_factory, self._clock)

        @recorder.track(BACKUP_JOB)
        def run() -> BackupReport:
            at = self._clock.now()
            target = (dest_dir or self._backup_dir) / f"dpm-{file_stamp(at)}.db"
            size = self._admin.backup(target)
            return BackupReport(path=target, size_bytes=size, at=at)

        report = run()
        with uow_factory() as uow:
            uow.meta.set(LAST_BACKUP_KEY, report.at.isoformat())
            uow.commit()
        return report

    def inspect_backup(self, source: Path) -> str:
        """복원 전에 백업 파일을 검사해 리비전을 돌려준다."""
        return self._admin.backup_revision(source)

    def restore(self, source: Path) -> RestoreReport:
        """현재 DB 를 남겨 둔 뒤 백업으로 바꾸고, 최신 스키마로 올린다.

        이 프로세스나 서버가 DB 를 열고 있지 않아야 한다.
        """
        revision = self._admin.backup_revision(source)
        safety = self._admin.restore(
            source, safety_dir=self._backup_dir / PRE_RESTORE_DIRNAME, now=self._clock.now()
        )
        migration = self.migrate()
        return RestoreReport(
            source=source, source_revision=revision, safety_snapshot=safety, migration=migration
        )
