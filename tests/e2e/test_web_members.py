"""프로젝트 멤버 화면 e2e — 상세 화면의 멤버 영역(#members)을 HTMX 로 바꾸는 흐름."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import PathsConfig, Settings
from tests.fakes.clock import FixedClock

BASE_URL = "http://127.0.0.1:8765"


class Browser:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        html = client.get("/").text
        match = re.search(r'X-CSRF-Token&#34;: &#34;([\w-]+)|"X-CSRF-Token": "([\w-]+)"', html)
        assert match
        self.token = match.group(1) or match.group(2)

    def get(self, url: str) -> str:
        res = self.client.get(url)
        assert res.status_code == 200, res.text
        return res.text

    def post(self, url: str, data: dict[str, str] | None = None) -> httpx2.Response:
        return self.client.post(
            url,
            data=data or {},
            headers={"x-csrf-token": self.token, "hx-request": "true", "origin": BASE_URL},
        )

    def create(self, url: str, data: dict[str, str]) -> str:
        res = self.post(url, data)
        assert "hx-redirect" in res.headers, res.text
        location: str = res.headers["hx-redirect"]
        return location


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[Browser]:
    container = Container(
        settings=Settings(paths=PathsConfig(data_dir=tmp_path / "data")), clock=FixedClock()
    )
    with TestClient(container.web_app(), base_url=BASE_URL) as client:
        yield Browser(client)
    container.close()


@pytest.fixture
def setup(browser: Browser) -> tuple[str, str]:
    """(프로젝트 주소, 담당자 id) — 고객사 소속 담당자 한 명."""
    org = browser.create("/organizations", {"name": "고객", "kind": "customer", "domains": "c.com"})
    contact = browser.create(
        "/contacts", {"name": "김고객", "emails": "kim@c.com", "title": "과장", "org_id": ""}
    )
    project = browser.create(
        "/projects",
        {
            "code": "P-1",
            "name": "n",
            "org_id": org.rsplit("/", 1)[1],
            "status": "active",
            "priority": "medium",
        },
    )
    return project, contact.rsplit("/", 1)[1]


def test_멤버_추가_역할_변경_제외(browser: Browser, setup: tuple[str, str]) -> None:
    project, contact_id = setup
    assert "아직 멤버가 없습니다" in browser.get(project)

    # 자동완성 → 이메일로 추가, 역할은 소속(고객사)으로 자동
    assert 'value="kim@c.com"' in browser.get("/contacts/suggest?contact=김")
    res = browser.post(f"{project}/members", {"contact": "kim@c.com", "role": ""})
    assert res.status_code == 200
    section = res.text
    assert section.lstrip().startswith('<section id="members">')
    assert "김고객" in section
    assert '<option value="customer" selected>' in section

    res = browser.post(f"{project}/members/{contact_id}/role", {"role": "pm"})
    assert '<option value="pm" selected>' in res.text

    detail = browser.get(project)
    assert "고객 담당 → PM" in detail  # 프로젝트 이력에 멤버 변경이 함께
    assert "P-1" in browser.get(f"/contacts/{contact_id}")  # 참여 프로젝트

    res = browser.post(f"{project}/members/{contact_id}/remove")
    assert "아직 멤버가 없습니다" in res.text
    assert "김고객" in browser.get("/history?entity=project_member")


def test_잘못된_추가는_영역_안에_오류(browser: Browser, setup: tuple[str, str]) -> None:
    project, _ = setup

    res = browser.post(f"{project}/members", {"contact": "없는사람", "role": ""})

    assert res.status_code == 200
    assert "등록된 담당자가 아닙니다: 없는사람" in res.text
    assert 'value="없는사람"' in res.text  # 입력값 유지


def test_보관된_프로젝트는_멤버_폼이_없고_변경은_거부(
    browser: Browser, setup: tuple[str, str]
) -> None:
    project, contact_id = setup
    browser.post(f"{project}/members", {"contact": "kim@c.com", "role": ""})
    browser.post(f"{project}/archive")

    assert "담당자 추가" not in browser.get(project)
    res = browser.post(f"{project}/members/{contact_id}/remove")
    assert res.headers["hx-retarget"] == "#flash"
    assert "보관된 프로젝트" in res.text
