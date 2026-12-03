"""주기 작업 실행 기록."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True, slots=True)
class JobRun:
    """작업 한 번의 실행. 끝나기 전에는 `finished_at`·`ok` 가 None."""

    job: str
    started_at: datetime
    finished_at: datetime | None = None
    ok: bool | None = None
    summary: str = ""
    error: str = ""
    id: int | None = None

    @property
    def running(self) -> bool:
        return self.finished_at is None

    def finish(self, *, at: datetime, ok: bool, summary: str = "", error: str = "") -> JobRun:
        """끝난 상태의 새 JobRun 을 돌려준다."""
        if not self.running:
            raise ValueError(f"이미 끝난 작업입니다: {self.job}")
        if at < self.started_at:
            raise ValueError("종료 시각이 시작 시각보다 앞설 수 없습니다")
        return replace(self, finished_at=at, ok=ok, summary=summary, error=error)
