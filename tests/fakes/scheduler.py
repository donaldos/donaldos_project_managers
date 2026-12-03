"""`Scheduler` 가짜 구현 — 시간이 흐르지 않고, `fire()` 로 직접 실행한다."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta


class ManualScheduler:
    def __init__(self) -> None:
        self.jobs: dict[str, tuple[Callable[[], None], timedelta]] = {}
        self.running = False

    def add_interval_job(self, job_id: str, func: Callable[[], None], interval: timedelta) -> None:
        self.jobs[job_id] = (func, interval)

    def job_ids(self) -> list[str]:
        return list(self.jobs)

    def start(self) -> None:
        self.running = True

    def shutdown(self) -> None:
        self.running = False

    def fire(self, job_id: str) -> None:
        self.jobs[job_id][0]()
