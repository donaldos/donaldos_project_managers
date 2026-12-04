"""담당자 화면 e2e — 실제 Container(임시 SQLite)."""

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
        assert res.status_code == 200 and "hx-redirect" in res.headers, res.text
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


CONTACT = {"name": "홍길동", "emails": "", "org_id": "", "title": "과장", "phone": "", "note": ""}


def test_담당자_흐름과_도메인_자동_연결(browser: Browser) -> None:
    org_url = browser.create(
        "/organizations", {"name": "에이씨미", "kind": "customer", "domains": "acme.com"}
    )
    assert "아직 담당자가 없습니다" in browser.get("/contacts")
    assert "(자동 — 이메일 도메인으로)" in browser.get("/contacts/new")

    url = browser.create("/contacts", CONTACT | {"emails": "Hong@ACME.com\nhong@gmail.com"})
    detail = browser.get(url)
    assert "에이씨미" in detail  # 자동 연결된 소속
    assert "hong@acme.com" in detail
    assert "(대표)" in detail
    assert "홍길동" in browser.get(org_url)  # 조직 화면의 소속 담당자

    # 수정 — 이력에 바뀐 필드
    browser.create(url, CONTACT | {"emails": "hong@acme.com", "title": "부장"})
    assert "과장 → 부장" in browser.get(url)

    # 보관 → 삭제
    browser.post(f"{url}/archive")
    assert "홍길동" in browser.get("/contacts?view=archived")
    assert "홍길동" not in browser.get("/contacts")
    browser.create(f"{url}/delete", {"confirm": "홍길동"})
    assert browser.client.get(url).status_code == 404
    assert "홍길동 (삭제됨)" in browser.get("/history?entity=contact")


def test_검색과_자동완성(browser: Browser) -> None:
    browser.create("/contacts", CONTACT | {"emails": "hong@acme.com"})
    browser.create("/contacts", CONTACT | {"name": "김철수", "emails": "kim@x.com"})

    html = browser.get("/contacts?q=ACME")
    assert "홍길동" in html and "김철수" not in html
    assert 'value="ACME"' in html  # 검색어 유지
    assert "에 맞는 담당자가 없습니다" in browser.get("/contacts?q=없는사람")

    options = browser.get("/contacts/suggest?q=김")
    assert "<html" not in options
    assert 'value="kim@x.com"' in options
    assert browser.get("/contacts/suggest?q=").strip() == ""


def test_주소_중복과_형식_오류는_폼에(browser: Browser) -> None:
    browser.create("/contacts", CONTACT | {"emails": "hong@acme.com"})

    res = browser.post("/contacts", CONTACT | {"name": "다른", "emails": "HONG@acme.com 잘못"})

    assert "hx-redirect" not in res.headers
    assert "이메일 형식이 아닙니다: 잘못" in res.text


def test_담당자가_있는_조직은_삭제할_수_없다(browser: Browser) -> None:
    org_url = browser.create("/organizations", {"name": "A", "kind": "customer", "domains": ""})
    browser.create("/contacts", CONTACT | {"org_id": org_url.rsplit("/", 1)[1]})
    browser.post(f"{org_url}/archive")

    res = browser.post(f"{org_url}/delete", {"confirm": "A"})

    assert res.headers["hx-retarget"] == "#flash"
    assert "담당자 1명" in res.text


def test_메뉴(browser: Browser) -> None:
    assert 'href="/contacts"' in browser.get("/")
