"""프로젝트 특성 화면 e2e — 상세 화면의 특성 영역(#traits)을 HTMX 로 바꾸는 흐름."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import PathsConfig, Settings
from tests.e2e.test_web_members import BASE_URL, Browser
from tests.fakes.clock import FixedClock


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[Browser]:
    container = Container(
        settings=Settings(paths=PathsConfig(data_dir=tmp_path / "data")), clock=FixedClock()
    )
    with TestClient(container.web_app(), base_url=BASE_URL) as client:
        yield Browser(client)
    container.close()


@pytest.fixture
def project(browser: Browser) -> str:
    org = browser.create(
        "/organizations", {"name": "수공", "kind": "customer", "domains": "kw.or.kr"}
    )
    return browser.create(
        "/projects",
        {
            "code": "KW",
            "name": "수자원",
            "org_id": org.rsplit("/", 1)[1],
            "status": "active",
            "priority": "medium",
        },
    )


def test_추가_제거_자동_도메인_이력(browser: Browser, project: str) -> None:
    page = browser.get(project)
    assert 'id="traits"' in page
    assert "kw.or.kr" in page and "자동 · 수공" in page

    res = browser.post(f"{project}/traits", {"kind": "keyword", "value": "수자원공사, K-water"})
    assert res.status_code == 200
    assert "K-water" in res.text
    assert 'value="keyword" selected' in res.text  # 같은 종류를 이어서 넣기 쉽게

    res = browser.post(f"{project}/traits", {"kind": "subject", "value": r"\[KW-\d+\]"})
    assert r"\[KW-\d+\]" in res.text

    res = browser.post(f"{project}/traits/remove", {"kind": "keyword", "value": "k-water"})
    assert "K-water" not in res.text and "수자원공사" in res.text

    page = browser.get(project)
    assert "핵심 키워드" in page and "수정" in page  # 변경 이력
    assert "프로젝트 특성" in browser.get("/history?entity=project_traits")


def test_잘못된_값은_영역_안에_오류(browser: Browser, project: str) -> None:
    res = browser.post(f"{project}/traits", {"kind": "subject", "value": "[깨진"})

    assert res.status_code == 200
    assert "정규식 오류" in res.text
    assert 'value="[깨진"' in res.text


def test_보관된_프로젝트는_추가_폼이_없고_요청은_flash(browser: Browser, project: str) -> None:
    browser.post(f"{project}/archive")

    assert 'hx-post="' + project + '/traits"' not in browser.get(project)
    res = browser.post(f"{project}/traits", {"kind": "keyword", "value": "콜봇"})
    assert res.headers.get("hx-retarget") == "#flash"
