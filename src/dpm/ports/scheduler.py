"""주기 작업 스케줄러 포트."""

from collections.abc import Callable
from datetime import timedelta
from typing import Protocol


class Scheduler(Protocol):
    def add_interval_job(self, job_id: str, func: Callable[[], None], interval: timedelta) -> None:
        """같은 작업이 겹쳐 돌지 않고, 밀린 실행은 한 번으로 합친다."""
        ...

    def job_ids(self) -> list[str]: ...

    def start(self) -> None: ...

    def shutdown(self) -> None: ...
