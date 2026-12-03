"""리포지토리 포트. 구현은 domain 객체를 주고받고, 저장 기술(ORM 행)을 밖으로 내보내지 않는다."""

from typing import Protocol

from dpm.domain.audit import AuditEntry
from dpm.domain.jobs import JobRun


class AppMetaRepository(Protocol):
    """앱 내부 키-값 (예: 마지막 백업 시각)."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...


class JobRunRepository(Protocol):
    def add(self, run: JobRun) -> JobRun:
        """저장하고 id 가 채워진 JobRun 을 돌려준다."""
        ...

    def update(self, run: JobRun) -> None:
        """id 로 찾아 상태를 갱신한다. 없으면 LookupError."""
        ...

    def get(self, run_id: int) -> JobRun | None: ...

    def recent(self, *, limit: int = 50, job: str | None = None) -> list[JobRun]:
        """최근 시작 순."""
        ...

    def running(self) -> list[JobRun]:
        """아직 끝나지 않은 실행 (오래된 순)."""
        ...


class AuditLogRepository(Protocol):
    def add(self, entry: AuditEntry) -> AuditEntry: ...

    def list_for(self, entity: str, entity_id: str) -> list[AuditEntry]:
        """오래된 순."""
        ...
