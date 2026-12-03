"""`ports.scheduler.Scheduler` 의 APScheduler 3.x 구현 (서버 프로세스 안 백그라운드 스레드)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

MISFIRE_GRACE_SECONDS = 300


class APSchedulerAdapter:
    def __init__(self) -> None:
        self._scheduler = BackgroundScheduler(
            job_defaults={
                "coalesce": True,  # 밀린 실행은 한 번으로
                "max_instances": 1,  # 같은 작업이 겹쳐 돌지 않게
                "misfire_grace_time": MISFIRE_GRACE_SECONDS,
            }
        )

    def add_interval_job(self, job_id: str, func: Callable[[], None], interval: timedelta) -> None:
        self._scheduler.add_job(
            func,
            IntervalTrigger(seconds=int(interval.total_seconds())),
            id=job_id,
            name=job_id,
            replace_existing=True,
        )

    def job_ids(self) -> list[str]:
        return [str(job.id) for job in self._scheduler.get_jobs()]

    def start(self) -> None:
        if not self._scheduler.running:
            self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
