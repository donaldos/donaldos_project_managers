"""주기 작업 목록. 각 단계에서 작업을 추가한다 (메일 수집 2-1, 캘린더 동기화 5-2, 백업 8-1 …).

작업 함수는 bootstrap 이 서비스를 주입해 만든다. 여기에는 등록 규칙만 둔다.
"""

from __future__ import annotations

from dpm.worker.scheduler import JobSpec


def default_jobs() -> list[JobSpec]:
    """0단계: 등록된 작업 없음 (스케줄러 골격만)."""
    return []
