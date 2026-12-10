"""주기 작업 실행 기록과 작업 상태(정상·실패·멈춤) 판정."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum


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


# 주기의 몇 배 동안 실행이 없으면 '멈춤'으로 본다 (서버 재시작·느린 수집 여유 포함)
STALE_FACTOR = 3
STALE_MIN = timedelta(minutes=30)


class JobState(StrEnum):
    OK = "ok"
    FAILING = "failing"  # 마지막 실행이 실패
    STALE = "stale"  # 한동안 실행되지 않음 (스케줄러가 멈췄거나 서버가 꺼져 있었음)
    NEVER = "never"  # 아직 한 번도 끝난 적 없음

    @property
    def label(self) -> str:
        return _STATE_LABELS[self]


_STATE_LABELS = {
    JobState.OK: "정상",
    JobState.FAILING: "실패",
    JobState.STALE: "멈춤",
    JobState.NEVER: "아직 없음",
}


@dataclass(frozen=True, slots=True)
class JobHealth:
    """작업 하나의 지금 상태 — 화면의 실패 배지와 작업 기록 화면에서 쓴다."""

    job: str
    label: str
    state: JobState
    last: JobRun | None  # 마지막으로 끝난 실행
    last_ok_at: datetime | None  # 마지막 성공 (끝난 시각)
    failures: int  # 마지막 성공 뒤 연달아 실패한 횟수 (살펴본 범위 안에서)
    running: bool  # 지금 실행 중

    @property
    def problem(self) -> bool:
        return self.state in (JobState.FAILING, JobState.STALE)


def job_health(
    job: str,
    label: str,
    runs: Sequence[JobRun],
    *,
    now: datetime,
    interval: timedelta,
    last_ok: JobRun | None = None,
) -> JobHealth:
    """runs = 이 작업의 최근 실행 (새것부터). last_ok = runs 밖까지 찾은 마지막 성공."""
    finished = [r for r in runs if not r.running]
    last = finished[0] if finished else None
    failures = 0
    for run in finished:
        if run.ok:
            break
        failures += 1
    ok_run = next((r for r in finished if r.ok), None) or last_ok
    if last is None:
        state = JobState.NEVER
    elif not last.ok:
        state = JobState.FAILING
    elif now - _latest_start(runs) > max(interval * STALE_FACTOR, STALE_MIN):
        state = JobState.STALE
    else:
        state = JobState.OK
    return JobHealth(
        job=job,
        label=label,
        state=state,
        last=last,
        last_ok_at=ok_run.finished_at if ok_run else None,
        failures=failures,
        running=any(r.running for r in runs),
    )


def _latest_start(runs: Sequence[JobRun]) -> datetime:
    return max(r.started_at for r in runs)
