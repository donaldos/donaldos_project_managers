"""`JobRun` 도메인 규칙."""

from __future__ import annotations

from datetime import timedelta

import pytest

from dpm.domain.jobs import JobRun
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
