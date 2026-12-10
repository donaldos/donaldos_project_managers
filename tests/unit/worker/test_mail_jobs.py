"""메일 수집 주기 작업 등록 — 계정마다 작업 하나, 실패는 예외로 (job_runs 에 실패 기록)."""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import pytest

from dpm.services.mail_classify import ClassifyReport, MailClassifyService
from dpm.services.mail_ingest import IngestReport, MailIngestService
from dpm.worker.jobs import MailIngestFailed, default_jobs, mail_jobs


class FakeIngest:
    def __init__(self, error: str = "") -> None:
        self.error = error
        self.calls: list[str | None] = []

    def run(self, account: str | None = None) -> list[IngestReport]:
        self.calls.append(account)
        return [IngestReport(account or "?", new=3, error=self.error)]


def test_계정마다_주기와_이름이_있는_작업() -> None:
    fake = FakeIngest()

    jobs = mail_jobs(lambda: cast(MailIngestService, fake), [("회사", 10), ("개인", 30)])

    assert [(j.name, j.interval) for j in jobs] == [
        ("mail_ingest:회사", timedelta(minutes=10)),
        ("mail_ingest:개인", timedelta(minutes=30)),
    ]
    assert jobs[0].func() == "회사: 새 메일 3 · 중복 0"
    assert fake.calls == ["회사"]


def test_수집_오류는_작업_실패로() -> None:
    fake = FakeIngest(error="메일 폴더가 없습니다")
    [job] = mail_jobs(lambda: cast(MailIngestService, fake), [("회사", 10)])

    with pytest.raises(MailIngestFailed, match="메일 폴더가 없습니다"):
        job.func()


class FakeClassify:
    def __init__(self) -> None:
        self.runs = 0

    def run(self) -> ClassifyReport:
        self.runs += 1
        return ClassifyReport(threads=2, assigned=1, unclassified=1)


def test_수집이_끝나면_분류한다() -> None:
    classify = FakeClassify()
    [job] = mail_jobs(
        lambda: cast(MailIngestService, FakeIngest()),
        [("회사", 10)],
        classify=lambda: cast(MailClassifyService, classify),
    )

    assert (
        job.func() == "회사: 새 메일 3 · 중복 0 / 분류: 스레드 2 · 프로젝트 1 · 미분류 1 (저신뢰 0)"
    )
    assert classify.runs == 1


def test_수집이_실패하면_분류하지_않는다() -> None:
    classify = FakeClassify()
    [job] = mail_jobs(
        lambda: cast(MailIngestService, FakeIngest(error="x")),
        [("회사", 10)],
        classify=lambda: cast(MailClassifyService, classify),
    )

    with pytest.raises(MailIngestFailed):
        job.func()
    assert classify.runs == 0


def test_수집·분류_끝에_자동_AI_정리_요약을_붙인다() -> None:
    summaries = iter(["AI 정리 2통", ""])
    [job] = mail_jobs(
        lambda: cast(MailIngestService, FakeIngest()),
        [("회사", 10)],
        digest=lambda: next(summaries),
    )

    assert job.func() == "회사: 새 메일 3 · 중복 0 / AI 정리 2통"
    assert job.func() == "회사: 새 메일 3 · 중복 0"  # 정리할 것이 없으면 덧붙이지 않음


def test_메일_계정이_없으면_작업도_없다() -> None:
    assert default_jobs() == []
    assert default_jobs(mail=lambda: cast(MailIngestService, FakeIngest())) == []
