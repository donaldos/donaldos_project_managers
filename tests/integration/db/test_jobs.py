"""job_runs 기록 데코레이터와 스케줄러 골격 (임시 SQLite)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.adapters.scheduler import FIRST_RUN_DELAY, APSchedulerAdapter
from dpm.domain.jobs import JobRun, JobState
from dpm.services.jobs import (
    HEALTH_RUNS,
    INTERRUPTED,
    MAX_ERROR_CHARS,
    JobRecorder,
    JobStatusService,
    WatchedJob,
)
from dpm.worker.scheduler import JobScheduler, JobSpec
from tests.fakes.clock import DEFAULT_NOW, FixedClock
from tests.fakes.scheduler import ManualScheduler


@pytest.fixture
def recorder(uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> JobRecorder:
    return JobRecorder(uow_factory, clock)


def runs(uow_factory: SqlAlchemyUnitOfWorkFactory, job: str | None = None) -> list[JobRun]:
    with uow_factory() as uow:
        return uow.job_runs.recent(job=job)


# ---------------------------------------------------------------- 데코레이터


def test_성공하면_ok와_summary를_기록한다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    @recorder.track("mail_ingest")
    def ingest(count: int) -> str:
        clock.advance(seconds=3)
        return f"새 메일 {count}건"

    assert ingest(12) == "새 메일 12건"

    [run] = runs(uow_factory)
    assert (run.job, run.ok, run.summary, run.error) == ("mail_ingest", True, "새 메일 12건", "")
    assert run.finished_at is not None
    assert run.finished_at - run.started_at == timedelta(seconds=3)


def test_문자열이_아닌_반환값은_summary에_남기지_않는다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    result = recorder.track("j")(lambda: {"n": 1})()

    assert result == {"n": 1}
    assert runs(uow_factory)[0].summary == ""


def test_실패하면_오류를_기록하고_예외는_그대로_올린다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    @recorder.track("mail_ingest")
    def ingest() -> None:
        raise ConnectionError("IMAP 서버 응답 없음")

    with pytest.raises(ConnectionError):
        ingest()

    [run] = runs(uow_factory)
    assert run.ok is False
    assert run.error == "ConnectionError: IMAP 서버 응답 없음"
    assert run.running is False


def test_긴_오류_메시지는_자른다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    def boom() -> None:
        raise ValueError("x" * 5000)

    with pytest.raises(ValueError):
        recorder.track("j")(boom)()

    assert len(runs(uow_factory)[0].error) == MAX_ERROR_CHARS


def test_작업_안의_트랜잭션이_실패해도_실패_기록은_남는다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    @recorder.track("j")
    def work() -> None:
        with uow_factory() as uow:
            uow.meta.set("partial", "x")
            raise RuntimeError("중간 실패")  # commit 전

    with pytest.raises(RuntimeError):
        work()

    with uow_factory() as uow:
        assert uow.meta.get("partial") is None
    assert runs(uow_factory)[0].ok is False


def test_중단된_실행을_정리한다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    stale = recorder.start("mail_ingest")  # 끝내지 못한 채 프로세스가 죽은 상황
    done = recorder.finish(recorder.start("backup"), ok=True)
    clock.advance(hours=1)

    assert recorder.close_interrupted() == 1
    assert recorder.close_interrupted() == 0

    with uow_factory() as uow:
        fixed = uow.job_runs.get(stale.id or 0)
        untouched = uow.job_runs.get(done.id or 0)
    assert fixed is not None and untouched is not None
    assert (fixed.ok, fixed.error) == (False, INTERRUPTED)
    assert untouched.ok is True


# ---------------------------------------------------------------- 스케줄러 골격


def test_시작하면_중단된_기록을_정리하고_작업을_등록한다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    recorder.start("old")
    fake = ManualScheduler()
    jobs = [
        JobSpec("a", lambda: "A", timedelta(minutes=10)),
        JobSpec("b", lambda: None, timedelta(hours=1)),
    ]
    scheduler = JobScheduler(fake, lambda: recorder, jobs)

    scheduler.start()

    assert fake.running is True
    assert fake.job_ids() == ["a", "b"]
    assert fake.jobs["a"][1] == timedelta(minutes=10)
    assert runs(uow_factory, "old")[0].error == INTERRUPTED
    scheduler.stop()
    assert fake.running is False


def test_예약_실행도_job_runs에_기록되고_실패는_스케줄러로_새지_않는다(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    def broken() -> None:
        raise RuntimeError("수집 실패")

    fake = ManualScheduler()
    scheduler = JobScheduler(
        fake,
        lambda: recorder,
        [
            JobSpec("ok_job", lambda: "완료", timedelta(minutes=1)),
            JobSpec("bad", broken, timedelta(minutes=1)),
        ],
    )
    scheduler.start()

    fake.fire("ok_job")
    fake.fire("bad")  # 예외가 밖으로 나오지 않아야 한다
    scheduler.run_now("ok_job")

    assert [r.summary for r in runs(uow_factory, "ok_job")] == ["완료", "완료"]
    [bad] = runs(uow_factory, "bad")
    assert (bad.ok, bad.error) == (False, "RuntimeError: 수집 실패")


def test_작업_이름이_겹치면_오류() -> None:
    spec = JobSpec("same", lambda: None, timedelta(minutes=1))

    with pytest.raises(ValueError, match="중복"):
        JobScheduler(ManualScheduler(), lambda: pytest.fail("호출되면 안 됨"), [spec, spec])


def test_APScheduler_어댑터_등록과_시작_종료() -> None:
    adapter = APSchedulerAdapter()
    adapter.add_interval_job("tick", lambda: None, timedelta(minutes=5))
    adapter.add_interval_job("tick", lambda: None, timedelta(minutes=1))  # 같은 id 는 교체

    adapter.start()
    try:
        assert adapter.job_ids() == ["tick"]
        # 첫 실행은 주기(1분)를 기다리지 않고 곧바로 (2-9)
        first = adapter._scheduler.get_job("tick").next_run_time
        assert first - datetime.now(UTC) < FIRST_RUN_DELAY + timedelta(seconds=5)
        adapter.start()  # 두 번 시작해도 오류 없음
    finally:
        adapter.shutdown()
    adapter.shutdown()  # 두 번 종료해도 오류 없음


# ---------------------------------------------------------------- 작업 상태 (2-9)


def test_작업_상태_서비스(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    watched = [
        WatchedJob("mail_ingest:회사", "메일 수집 · 회사", timedelta(minutes=10)),
        WatchedJob("mail_ingest:개인", "메일 수집 · 개인", timedelta(minutes=10)),
    ]
    svc = JobStatusService(uow_factory, clock, watched)
    recorder.finish(recorder.start("mail_ingest:회사"), ok=True, summary="새 메일 3")
    for _ in range(HEALTH_RUNS + 1):  # 살펴보는 범위보다 많이 연달아 실패
        clock.advance(minutes=10)
        recorder.finish(recorder.start("mail_ingest:회사"), ok=False, error="X: 로그인 실패")
    recorder.finish(recorder.start("backup"), ok=False)  # 지켜보지 않는 작업

    company, personal = svc.health()

    assert (company.state, company.failures) == (JobState.FAILING, HEALTH_RUNS)
    assert company.last_ok_at == DEFAULT_NOW  # 범위 밖의 성공을 따로 찾았다
    assert personal.state == JobState.NEVER
    assert [h.job for h in svc.problems()] == ["mail_ingest:회사"]
    assert svc.labels()["mail_ingest:개인"] == "메일 수집 · 개인"
    assert len(svc.recent(limit=5)) == 5


def test_last_ok_는_성공이_없으면_None(
    recorder: JobRecorder, uow_factory: SqlAlchemyUnitOfWorkFactory
) -> None:
    recorder.finish(recorder.start("j"), ok=False)

    with uow_factory() as uow:
        assert uow.job_runs.last_ok("j") is None
        assert uow.job_runs.last_ok("없음") is None
