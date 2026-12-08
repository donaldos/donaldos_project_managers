"""대시보드 일정 7일 (ADR 0012) — 실제 Container 에 가짜 캘린더 응답을 넣어 화면을 본다."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import CalendarConfig, CalendarSourceConfig, PathsConfig, Settings
from dpm.core.errors import CalendarError
from tests.fakes.clock import FixedClock
from tests.fakes.ical import event, ics
from tests.fakes.secrets import InMemorySecretStore

BASE_URL = "http://127.0.0.1:8765"
SECRET_URL = "https://calendar.google.com/calendar/ical/x/private-SECRET/basic.ics"
DATA = ics(
    event(
        "DTSTART;TZID=Asia/Seoul:20261203T100000",
        "DTEND;TZID=Asia/Seoul:20261203T110000",
        "SUMMARY:효성 회의",
        uid="a",
    ),
    event("DTSTART;VALUE=DATE:20261205", "SUMMARY:주말 작업", uid="b"),
    event("DTSTART;VALUE=DATE:20261210", "SUMMARY:다음 주 일정", uid="c"),
)


def settings(tmp_path: Path, **calendar: object) -> Settings:
    cfg = {
        "enabled": True,
        "timezone": "Asia/Seoul",
        "sources": [
            CalendarSourceConfig(name="업무", calendar_name="페르소나에이아이 업무대시보드")
        ],
    } | calendar
    return Settings(paths=PathsConfig(data_dir=tmp_path / "data"), calendar=CalendarConfig(**cfg))


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def fake_fetch(url: str) -> bytes:
        calls.append(url)
        return DATA

    monkeypatch.setattr("dpm.adapters.calendar.ical_source.fetch_url", fake_fetch)
    return calls


def page(container: Container) -> str:
    with TestClient(container.web_app(), base_url=BASE_URL) as client:
        res = client.get("/")
        assert res.status_code == 200
        return res.text


@pytest.fixture
def container(tmp_path: Path) -> Iterator[Container]:
    c = Container(
        settings=settings(tmp_path),
        clock=FixedClock(),
        secret_store=InMemorySecretStore({"calendar:업무": SECRET_URL}),
    )
    yield c
    c.close()


def test_오늘_앞뒤_3일_일정을_보여_준다(container: Container, fetched: list[str]) -> None:
    html = page(container)

    assert len(re.findall(r'class="day[ "]', html)) == 7
    assert "11/30" in html and "12/6" in html and "12/7" not in html
    assert 'aria-current="date"' in html and "목 · 오늘" in html
    assert "효성 회의" in html and "10:00~11:00" in html
    assert "주말 작업" in html and "다음 주 일정" not in html
    assert "오늘 일정" in html
    assert fetched == [SECRET_URL]
    assert "private-SECRET" not in html


def test_캘린더를_못_읽어도_대시보드는_열린다(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(url: str) -> bytes:
        raise CalendarError(
            "캘린더를 받을 수 없습니다: HTTP 404 — 비공개 주소가 바뀌었거나(재설정) 잘못됨"
        )

    monkeypatch.setattr("dpm.adapters.calendar.ical_source.fetch_url", broken)

    html = page(container)

    assert "업무: 캘린더를 받을 수 없습니다: HTTP 404" in html
    assert len(re.findall(r'class="day[ "]', html)) == 7


def test_비공개_주소가_없으면_안내한다(tmp_path: Path, fetched: list[str]) -> None:
    c = Container(
        settings=settings(tmp_path), clock=FixedClock(), secret_store=InMemorySecretStore()
    )
    try:
        html = page(c)
    finally:
        c.close()

    assert "dpm secret set calendar:업무" in html
    assert fetched == []


def test_캘린더를_켜지_않으면_일정_칸이_없다(tmp_path: Path, fetched: list[str]) -> None:
    c = Container(settings=settings(tmp_path, enabled=False), clock=FixedClock())
    try:
        html = page(c)
    finally:
        c.close()

    assert 'id="week"' not in html
    assert "캘린더 미설정" in html
    assert fetched == []
