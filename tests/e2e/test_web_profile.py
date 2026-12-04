"""내 프로필 화면 e2e — 실제 Container(임시 SQLite)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import MeConfig, PathsConfig, Settings
from tests.fakes.clock import FixedClock

BASE_URL = "http://127.0.0.1:8765"


@pytest.fixture
def container(tmp_path: Path) -> Iterator[Container]:
    settings = Settings(
        me=MeConfig(name="설정의 홍길동", emails=["hong@company.com"]),
        paths=PathsConfig(data_dir=tmp_path / "data"),
    )
    c = Container(settings=settings, clock=FixedClock())
    yield c
    c.close()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(container.web_app(), base_url=BASE_URL) as c:
        yield c


def post(client: TestClient, data: dict[str, str]) -> tuple[int, dict[str, str], str]:
    html = client.get("/").text
    match = re.search(r'X-CSRF-Token&#34;: &#34;([\w-]+)|"X-CSRF-Token": "([\w-]+)"', html)
    assert match
    res = client.post(
        "/profile",
        data=data,
        headers={"x-csrf-token": match.group(1) or match.group(2), "origin": BASE_URL},
    )
    return res.status_code, dict(res.headers), res.text


def test_설정_초기값을_보여주고_저장하면_DB_값이_쓰인다(
    client: TestClient, container: Container
) -> None:
    page = client.get("/profile").text
    assert "아직 저장하지 않았습니다" in page
    assert 'value="설정의 홍길동"' in page
    assert "hong@company.com" in page
    assert "설정의 홍길동 님의 프로젝트 현황" in client.get("/").text

    status, headers, _ = post(
        client,
        {
            "name": "홍길동",
            "emails": "hong@company.com\nhong.alias@company.com",
            "signature": "드림",
        },
    )
    assert status == 200 and headers["hx-redirect"] == "/profile?saved=1"

    page = client.get("/profile?saved=1").text
    assert "저장했습니다" in page
    assert "아직 저장하지 않았습니다" not in page
    assert "생성" in page  # 변경 이력
    assert "홍길동 님의 프로젝트 현황" in client.get("/").text
    assert container.profile().is_mine("Hong.Alias@company.com")
    assert "내 프로필" in client.get("/history?entity=profile").text


def test_잘못된_입력은_폼에_오류(client: TestClient) -> None:
    status, headers, html = post(client, {"name": "", "emails": "잘못", "signature": ""})

    assert status == 200
    assert "hx-redirect" not in headers
    assert "이름을 입력하세요" in html
    assert "이메일 형식이 아닙니다: 잘못" in html


def test_메뉴에_내_프로필(client: TestClient) -> None:
    assert 'href="/profile"' in client.get("/").text
