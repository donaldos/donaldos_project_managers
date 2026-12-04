"""메일 수집 주기 작업 등록 — 계정마다 작업 하나, 실패는 예외로 (job_runs 에 실패 기록)."""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import pytest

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


def test_메일_계정이_없으면_작업도_없다() -> None:
    assert default_jobs() == []
    assert default_jobs(mail=lambda: cast(MailIngestService, FakeIngest())) == []
