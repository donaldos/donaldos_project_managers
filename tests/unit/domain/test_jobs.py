"""`JobRun` 도메인 규칙."""

from __future__ import annotations

from datetime import timedelta

import pytest

from dpm.domain.jobs import JobRun, JobState, job_health
from tests.fakes.clock import DEFAULT_NOW


def test_시작한_작업은_실행_중이다() -> None:
    run = JobRun(job="mail_ingest", started_at=DEFAULT_NOW)

    assert run.running is True
    assert run.ok is None


def test_finish는_끝난_새_객체를_돌려준다() -> None:
    run = JobRun(job="mail_ingest", started_at=DEFAULT_NOW, id=7)
    end = DEFAULT_NOW + timedelta(seconds=3)

    done = run.finish(at=end, ok=False, summary="0건", error="IMAP 로그인 실패")

    assert run.running is True  # 원본은 그대로
    assert done.running is False
    assert (done.id, done.finished_at, done.ok, done.error) == (7, end, False, "IMAP 로그인 실패")


def test_이미_끝난_작업은_다시_끝낼_수_없다() -> None:
    done = JobRun(job="j", started_at=DEFAULT_NOW).finish(at=DEFAULT_NOW, ok=True)

    with pytest.raises(ValueError, match="이미 끝난"):
        done.finish(at=DEFAULT_NOW, ok=True)


def test_종료_시각이_시작보다_앞서면_오류() -> None:
    run = JobRun(job="j", started_at=DEFAULT_NOW)

    with pytest.raises(ValueError, match="앞설 수 없습니다"):
        run.finish(at=DEFAULT_NOW - timedelta(seconds=1), ok=True)


# ---------------------------------------------------------------- 작업 상태 (2-9)

TEN_MIN = timedelta(minutes=10)


def run_at(minutes_ago: float, *, ok: bool | None, error: str = "") -> JobRun:
    """minutes_ago 분 전에 시작해 1초 뒤 끝난 실행 (ok=None 이면 실행 중)."""
    start = DEFAULT_NOW - timedelta(minutes=minutes_ago)
    run = JobRun(job="mail_ingest:회사", started_at=start)
    if ok is None:
        return run
    return run.finish(at=start + timedelta(seconds=1), ok=ok, error=error)


def test_마지막_실행이_성공이면_정상() -> None:
    h = job_health(
        "j", "작업", [run_at(5, ok=True), run_at(15, ok=False)], now=DEFAULT_NOW, interval=TEN_MIN
    )

    assert (h.state, h.problem, h.failures) == (JobState.OK, False, 0)
    assert h.last_ok_at == DEFAULT_NOW - timedelta(minutes=5) + timedelta(seconds=1)


def test_마지막_실행이_실패면_연속_실패_횟수와_마지막_성공() -> None:
    runs = [run_at(5, ok=False, error="로그인 실패"), run_at(15, ok=False), run_at(25, ok=True)]

    h = job_health("j", "작업", runs, now=DEFAULT_NOW, interval=TEN_MIN)

    assert (h.state, h.problem, h.failures) == (JobState.FAILING, True, 2)
    assert h.last is not None and h.last.error == "로그인 실패"
    assert h.last_ok_at == runs[2].finished_at


def test_살펴본_범위에_성공이_없으면_따로_찾은_마지막_성공을_쓴다() -> None:
    old_ok = run_at(600, ok=True)

    h = job_health(
        "j", "작업", [run_at(5, ok=False)], now=DEFAULT_NOW, interval=TEN_MIN, last_ok=old_ok
    )

    assert h.last_ok_at == old_ok.finished_at


def test_주기의_3배와_30분을_넘게_실행이_없으면_멈춤() -> None:
    fresh = job_health("j", "작업", [run_at(29, ok=True)], now=DEFAULT_NOW, interval=TEN_MIN)
    stale = job_health("j", "작업", [run_at(31, ok=True)], now=DEFAULT_NOW, interval=TEN_MIN)
    long_interval = job_health(
        "j", "작업", [run_at(100, ok=True)], now=DEFAULT_NOW, interval=timedelta(hours=1)
    )

    assert fresh.state == JobState.OK
    assert (stale.state, stale.problem) == (JobState.STALE, True)
    assert long_interval.state == JobState.OK  # 1시간 주기면 3시간까지 기다린다


def test_오래_끝나지_않는_실행도_멈춤으로_본다() -> None:
    h = job_health(
        "j", "작업", [run_at(40, ok=None), run_at(50, ok=True)], now=DEFAULT_NOW, interval=TEN_MIN
    )

    assert (h.state, h.running) == (JobState.STALE, True)


def test_실행_중인_것은_결과로_보지_않는다() -> None:
    h = job_health(
        "j", "작업", [run_at(0, ok=None), run_at(10, ok=False)], now=DEFAULT_NOW, interval=TEN_MIN
    )

    assert (h.state, h.running, h.failures) == (JobState.FAILING, True, 1)


def test_끝난_실행이_없으면_아직_없음() -> None:
    assert job_health("j", "작업", [], now=DEFAULT_NOW, interval=TEN_MIN).state == JobState.NEVER
    h = job_health("j", "작업", [run_at(1, ok=None)], now=DEFAULT_NOW, interval=TEN_MIN)
    assert (h.state, h.problem, h.label) == (JobState.NEVER, False, "작업")
