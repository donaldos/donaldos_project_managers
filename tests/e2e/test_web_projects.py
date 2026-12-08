"""프로젝트·조직·변경 이력 화면 e2e — 실제 Container(임시 SQLite)로 HTMX 요청 흐름을 따라간다."""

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
    """TestClient + CSRF 토큰 + HTMX 헤더."""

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


@pytest.fixture
def container(tmp_path: Path) -> Iterator[Container]:
    c = Container(
        settings=Settings(paths=PathsConfig(data_dir=tmp_path / "data")), clock=FixedClock()
    )
    yield c
    c.close()


@pytest.fixture
def browser(container: Container) -> Iterator[Browser]:
    with TestClient(container.web_app(), base_url=BASE_URL) as client:
        yield Browser(client)


def redirect_of(res: httpx2.Response) -> str:
    assert res.status_code == 200, res.text
    location: str = res.headers["hx-redirect"]
    return location


PROJECT = {
    "code": "PRJ-1",
    "name": "첫 프로젝트",
    "org_id": "",
    "type": "구축",
    "status": "active",
    "priority": "high",
    "start_date": "2026-12-01",
    "end_date": "",
    "description": "",
}


# ---------------------------------------------------------------- 프로젝트


def test_프로젝트_등록_수정_보관_복원_삭제_흐름(browser: Browser) -> None:
    assert "아직 프로젝트가 없습니다" in browser.get("/projects")
    assert 'name="code"' in browser.get("/projects/new")

    url = redirect_of(browser.post("/projects", PROJECT))
    assert re.fullmatch(r"/projects/[0-9a-f-]{36}", url)
    detail = browser.get(url)
    assert "PRJ-1 · 첫 프로젝트" in detail
    assert "생성" in detail  # 변경 이력
    assert "PRJ-1" in browser.get("/projects")

    # 수정 — 폼 초기값, 바뀐 필드만 이력에
    assert 'value="PRJ-1"' in browser.get(f"{url}/edit")
    assert redirect_of(browser.post(url, PROJECT | {"name": "바뀐 이름"})) == url
    detail = browser.get(url)
    assert "바뀐 이름" in detail
    assert "첫 프로젝트 → 바뀐 이름" in detail

    # 보관 전에는 삭제 불가
    assert "보관한 항목만" in browser.get(f"{url}/delete")

    assert redirect_of(browser.post(f"{url}/archive")) == url
    assert "보관된 프로젝트입니다" in browser.get(url)
    assert "PRJ-1" not in browser.get("/projects")
    assert "PRJ-1" in browser.get("/projects?view=archived")

    redirect_of(browser.post(f"{url}/restore"))
    assert "PRJ-1" in browser.get("/projects")

    # 다시 보관 → 확인 입력이 틀리면 폼에 오류, 맞으면 삭제
    browser.post(f"{url}/archive")
    wrong = browser.post(f"{url}/delete", {"confirm": "prj-1"})
    assert wrong.status_code == 200
    assert "정확히 입력" in wrong.text
    assert redirect_of(browser.post(f"{url}/delete", {"confirm": "PRJ-1"})).startswith("/projects")
    assert browser.client.get(url).status_code == 404

    history = browser.get("/history")
    for label in ("생성", "수정", "보관", "복원", "삭제"):
        assert label in history
    assert "PRJ-1 · 바뀐 이름 (삭제됨)" in history


def test_검증_오류는_폼_조각으로_돌아온다(browser: Browser) -> None:
    res = browser.post("/projects", PROJECT | {"code": "", "end_date": "2026-11-01"})

    assert res.status_code == 200
    assert "hx-redirect" not in res.headers
    html = res.text
    assert "<html" not in html  # 페이지 전체가 아니라 폼만
    assert "코드를 입력하세요" in html
    assert "종료일이 시작일보다 앞설 수 없습니다" in html
    assert 'value="첫 프로젝트"' in html  # 입력값 유지


def test_Notion_링크를_저장하면_상세·목록에서_새_탭으로_열린다(browser: Browser) -> None:
    assert 'name="notion_url"' in browser.get("/projects/new")
    url = redirect_of(browser.post("/projects", PROJECT | {"notion_url": "www.notion.so/Plan-01"}))

    link = 'href="https://www.notion.so/Plan-01" target="_blank" rel="noopener noreferrer"'
    assert link in browser.get(url)
    assert link in browser.get("/projects")
    assert 'value="https://www.notion.so/Plan-01"' in browser.get(f"{url}/edit")

    # 지우면 링크도 사라지고 이력에 남는다
    redirect_of(browser.post(url, PROJECT | {"notion_url": ""}))
    detail = browser.get(url)
    assert "Notion 페이지 열기" not in detail
    assert "Notion 링크" in detail


def test_Notion_이_아닌_주소는_폼_오류(browser: Browser) -> None:
    res = browser.post("/projects", PROJECT | {"notion_url": "javascript:alert(1)"})

    assert "hx-redirect" not in res.headers
    assert "Notion 페이지 주소를 붙여 넣으세요" in res.text
    assert "아직 프로젝트가 없습니다" in browser.get("/projects")


def test_코드_중복(browser: Browser) -> None:
    browser.post("/projects", PROJECT)

    res = browser.post("/projects", PROJECT | {"code": "prj-1"})

    assert "이미 쓰는 코드입니다" in res.text


def test_보관된_것을_다시_보관하면_알림_영역에_오류(browser: Browser) -> None:
    url = redirect_of(browser.post("/projects", PROJECT))
    browser.post(f"{url}/archive")

    res = browser.post(f"{url}/archive")

    assert res.headers["hx-retarget"] == "#flash"
    assert "이미 보관된" in res.text


def test_순서_이동과_상태_필터(browser: Browser) -> None:
    for code in ("A-1", "B-1"):
        browser.post("/projects", PROJECT | {"code": code})
    b_id = re.findall(r'/projects/([0-9a-f-]{36})"', browser.get("/projects"))[1]

    res = browser.post(f"/projects/{b_id}/move?direction=up")

    assert res.headers["hx-refresh"] == "true"
    html = browser.get("/projects")
    assert html.index("B-1") < html.index("A-1")
    assert "A-1" not in browser.get("/projects?status=closed")
    assert "A-1" in browser.get("/projects?status=")  # 빈 값 = 전체


def test_CSRF_토큰_없이는_등록_불가(browser: Browser) -> None:
    res = browser.client.post("/projects", data=PROJECT)

    assert res.status_code == 403
    assert "PRJ-1" not in browser.get("/projects")


def test_없는_프로젝트는_404(browser: Browser) -> None:
    res = browser.client.get("/projects/nope")

    assert res.status_code == 404
    assert "프로젝트를 찾을 수 없습니다" in res.text


# ---------------------------------------------------------------- 조직


def test_조직_등록과_프로젝트_연결(browser: Browser) -> None:
    org_url = redirect_of(
        browser.post(
            "/organizations",
            {"name": "에이씨미", "kind": "customer", "domains": "acme.com\nACME.co.kr", "note": ""},
        )
    )
    org_id = org_url.rsplit("/", 1)[1]
    assert "acme.com, acme.co.kr" in browser.get(org_url)
    assert "에이씨미" in browser.get("/projects/new")  # 고객사 선택지

    project_url = redirect_of(browser.post("/projects", PROJECT | {"org_id": org_id}))
    assert "에이씨미" in browser.get(project_url)
    assert "PRJ-1" in browser.get(org_url)  # 연결된 프로젝트

    # 프로젝트가 쓰는 조직은 보관 후에도 삭제할 수 없다
    browser.post(f"{org_url}/archive")
    res = browser.post(f"{org_url}/delete", {"confirm": "에이씨미"})
    assert res.headers["hx-retarget"] == "#flash"
    assert "삭제할 수 없습니다" in res.text


def test_조직_도메인_중복은_폼_오류(browser: Browser) -> None:
    browser.post("/organizations", {"name": "A", "kind": "customer", "domains": "a.com"})

    res = browser.post("/organizations", {"name": "B", "kind": "partner", "domains": "A.com"})

    assert "다른 조직에 이미 등록된 도메인" in res.text


def test_대시보드는_사용_중인_프로젝트와_진행_수를_보여_준다(browser: Browser) -> None:
    assert "아직 프로젝트가 없습니다" in browser.get("/")
    browser.post("/projects", PROJECT)
    browser.post("/projects", PROJECT | {"code": "PRJ-2", "name": "대기 건", "status": "waiting"})
    archived = redirect_of(browser.post("/projects", PROJECT | {"code": "PRJ-3", "name": "옛것"}))
    browser.post(f"{archived}/archive")

    html = browser.get("/")

    assert "아직 프로젝트가 없습니다" not in html
    assert "첫 프로젝트" in html and "대기 건" in html
    assert "옛것" not in html  # 보관된 프로젝트는 빼고
    kpi = re.search(r"진행 프로젝트</span><span class=\"kpi-value\">(\d+)<", html)
    assert kpi and kpi.group(1) == "1"  # '진행' 상태만 센다
    assert "/mails?project=" in html


def test_메뉴에_새_화면이_있다(browser: Browser) -> None:
    html = browser.get("/")
    for href in ("/projects", "/organizations", "/history"):
        assert f'href="{href}"' in html
    assert 'id="flash"' in html
