"""수집 실패 화면 표시 (2-9) — 화면 위쪽 배지와 작업 기록 화면."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import MailAccount, MailConfig, MeConfig, PathsConfig, Settings
from tests.e2e.test_web_mails import BASE_URL, ME, ok
from tests.fakes.clock import FixedClock

JOB = "mail_ingest:회사"


@pytest.fixture
def container(tmp_path: Path, mail_root: Path) -> Iterator[Container]:
    settings = Settings(
        me=MeConfig(name="나", emails=[ME]),
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(accounts=[MailAccount(name="회사", kind="eml_dir", path=mail_root)]),
    )
    c = Container(settings=settings, clock=FixedClock())
    yield c
    c.close()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(container.web_app(), base_url=BASE_URL) as tc:
        yield tc


def record(container: Container, *, ok: bool, summary: str = "", error: str = "") -> None:
    rec = container.job_recorder()
    rec.finish(rec.start(JOB), ok=ok, summary=summary, error=error)


def test_모든_화면이_배지를_불러온다(client: TestClient) -> None:
    assert 'hx-get="/jobs/alert"' in ok(client, "/")


def test_아직_수집_전이면_배지가_없다(client: TestClient) -> None:
    assert "수집" not in ok(client, "/jobs/alert")
    assert "아직 없음" in ok(client, "/jobs")


def test_수집이_실패하면_빨간_배지와_오류_내용(client: TestClient, container: Container) -> None:
    record(container, ok=True, summary="새 메일 3")
    record(container, ok=False, error="MailIngestFailed: 폴더를 열 수 없습니다")

    alert = ok(client, "/jobs/alert")
    page = ok(client, "/jobs")

    assert "badge-job-fail" in alert and "수집 실패" in alert and 'href="/jobs"' in alert
    assert "메일 수집 · 회사" in page and "폴더를 열 수 없습니다" in page
    assert "MailIngestFailed" not in page  # 예외 이름은 떼고 보여 준다
    assert "새 메일 3" in page  # 최근 실행 목록


def test_다시_성공하면_정상으로(client: TestClient, container: Container) -> None:
    record(container, ok=False, error="X: 실패")
    record(container, ok=True, summary="새 메일 0")

    alert = ok(client, "/jobs/alert")

    assert "수집 정상" in alert and "badge-job-fail" not in alert


def test_메일_계정이_없으면_지켜볼_작업이_없다(tmp_path: Path) -> None:
    c = Container(settings=Settings(paths=PathsConfig(data_dir=tmp_path / "d")), clock=FixedClock())
    with TestClient(c.web_app(), base_url=BASE_URL) as tc:
        alert, page = ok(tc, "/jobs/alert"), ok(tc, "/jobs")
    c.close()

    assert alert.strip() == ""
    assert "지켜보는 작업이 없습니다" in page
