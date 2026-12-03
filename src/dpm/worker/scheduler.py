"""주기 작업 스케줄러 골격 — 서버 프로세스 안에서 돈다.

작업은 `JobSpec` 으로 등록하고, 실행마다 job_runs 에 기록된다(`JobRecorder.track`).
작업이 실패해도 스케줄러는 계속 돌고, 실패는 job_runs 와 로그에 남는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from dpm.ports.scheduler import Scheduler
from dpm.services.jobs import JobRecorder

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class JobSpec:
    name: str  # job_runs.job 에 기록되는 이름
    func: Callable[[], object]  # 문자열을 돌려주면 summary 로 기록
    interval: timedelta


class JobScheduler:
    def __init__(
        self,
        scheduler: Scheduler,
        recorder: Callable[[], JobRecorder],
        jobs: Sequence[JobSpec],
    ) -> None:
        # recorder 는 DB 를 열기 때문에 start() 에서 만든다
        self._scheduler = scheduler
        self._recorder_factory = recorder
        self._jobs = {spec.name: spec for spec in jobs}
        if len(self._jobs) != len(jobs):
            raise ValueError("작업 이름이 중복됩니다")
        self._wrapped: dict[str, Callable[[], None]] = {}

    def start(self) -> None:
        recorder = self._recorder_factory()
        recorder.close_interrupted()
        for spec in self._jobs.values():
            wrapped = _wrap(recorder, spec)
            self._wrapped[spec.name] = wrapped
            self._scheduler.add_interval_job(spec.name, wrapped, spec.interval)
        self._scheduler.start()
        log.info("스케줄러 시작", extra={"jobs": sorted(self._jobs)})

    def stop(self) -> None:
        self._scheduler.shutdown()

    def run_now(self, name: str) -> None:
        """등록된 작업을 지금 한 번 실행한다 (화면의 '지금 실행' 버튼·테스트용)."""
        self._wrapped[name]()


def _wrap(recorder: JobRecorder, spec: JobSpec) -> Callable[[], None]:
    tracked = recorder.track(spec.name)(spec.func)

    def run() -> None:
        try:
            tracked()
        except Exception:  # 기록은 track 이 했다. 스케줄러 스레드로 예외를 넘기지 않는다
            log.exception("주기 작업 실패", extra={"job": spec.name})

    return run
