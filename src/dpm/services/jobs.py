"""주기 작업 실행 기록 (job_runs).

    recorder = JobRecorder(uow_factory, clock)

    @recorder.track("mail_ingest")
    def ingest() -> str:
        ...
        return "새 메일 12건"      # 문자열을 돌려주면 summary 로 기록

시작과 종료는 각각 별도 트랜잭션으로 기록한다 — 작업 자체의 트랜잭션과 섞이지 않고,
작업이 실패해도 실패 기록은 남는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import wraps

from dpm.domain.jobs import JobRun
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWorkFactory

log = logging.getLogger(__name__)

MAX_ERROR_CHARS = 2000
INTERRUPTED = "중단됨 — 작업이 끝나기 전에 프로세스가 종료됨"


def describe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return text[:MAX_ERROR_CHARS]


class JobRecorder:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def start(self, job: str) -> JobRun:
        with self._uow_factory() as uow:
            run = uow.job_runs.add(JobRun(job=job, started_at=self._clock.now()))
            uow.commit()
        return run

    def finish(self, run: JobRun, *, ok: bool, summary: str = "", error: str = "") -> JobRun:
        done = run.finish(at=self._clock.now(), ok=ok, summary=summary, error=error)
        with self._uow_factory() as uow:
            uow.job_runs.update(done)
            uow.commit()
        return done

    def track[**P, R](self, job: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
        """함수 실행을 job_runs 에 기록하는 데코레이터. 예외는 기록한 뒤 그대로 다시 올린다."""

        def decorate(func: Callable[P, R]) -> Callable[P, R]:
            @wraps(func)
            def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
                run = self.start(job)
                try:
                    result = func(*args, **kwargs)
                except BaseException as exc:
                    self.finish(run, ok=False, error=describe_error(exc))
                    raise
                summary = result if isinstance(result, str) else ""
                self.finish(run, ok=True, summary=summary)
                return result

            return wrapper

        return decorate

    def close_interrupted(self) -> int:
        """이전 프로세스가 끝내지 못한 실행을 실패로 정리한다. 정리한 개수를 돌려준다."""
        now = self._clock.now()
        with self._uow_factory() as uow:
            stale = uow.job_runs.running()
            for run in stale:
                uow.job_runs.update(
                    run.finish(at=max(now, run.started_at), ok=False, error=INTERRUPTED)
                )
            uow.commit()
        if stale:
            log.warning("중단된 작업 기록 정리", extra={"count": len(stale)})
        return len(stale)
