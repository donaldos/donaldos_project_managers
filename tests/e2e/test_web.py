"""웹 앱 e2e (TestClient) — 레이아웃, /healthz, Host/Origin 검사, CSRF, 보안 헤더."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dpm import __version__
from dpm.bootstrap import Container
from dpm.core.config import MeConfig, Settings
from dpm.domain.profile import Profile
from dpm.services.calendar import CalendarService
from dpm.web.app import create_app
from dpm.web.security import CSRF_COOKIE
from tests.fakes.clock import FixedClock

BASE_URL = "http://127.0.0.1:8765"
SAME_ORIGIN = BASE_URL


class FakeProfiles:
    def __init__(self, name: str) -> None:
        self._profile = Profile(name=name)

    def get(self) -> Profile:
        return self._profile


class EmptyList:
    """대시보드가 묻는 목록 — 이 테스트는 데이터가 없는 레이아웃·보안만 본다."""

    def find(self, **_: object) -> list[object]:
        return []

    def unclassified_count(self) -> int:
        return 0


class FakeServices:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def settings(self) -> Settings:
        return self._settings

    def profile(self) -> FakeProfiles:
        return FakeProfiles(self._settings.me.name)

    def projects(self) -> EmptyList:
        return EmptyList()

    def organizations(self) -> EmptyList:
        return EmptyList()

    def mail_query(self) -> EmptyList:
        return EmptyList()

    def calendar(self) -> CalendarService:
        return CalendarService([], FixedClock(), tz=UTC)


@pytest.fixture
def app() -> FastAPI:
    app = create_app(FakeServices(Settings(me=MeConfig(name="홍길동"))))

    @app.post("/_test/echo")  # 아직 변경 요청 라우트가 없어 테스트용으로 하나 둔다
    def echo() -> dict[str, bool]:
        return {"ok": True}

    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL) as c:
        yield c


def csrf_token(client: TestClient) -> str:
    """대시보드를 열어 쿠키를 받고, 페이지에 심긴 토큰을 돌려준다."""
    html = client.get("/").text
    match = re.search(
        r'&#34;X-CSRF-Token&#34;: &#34;([\w-]+)&#34;|"X-CSRF-Token": "([\w-]+)"', html
    )
    assert match, "페이지에 CSRF 토큰이 없음"
    return match.group(1) or match.group(2)


# ---------------------------------------------------------------- 화면·상태


def test_healthz(client: TestClient) -> None:
    res = client.get("/healthz")

    assert res.status_code == 200
    assert res.json() == {"app": "dpm", "status": "ok", "version": __version__}


def test_대시보드는_기본_레이아웃으로_그려진다(client: TestClient) -> None:
    res = client.get("/")

    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    html = res.text
    assert "<title>대시보드 · DPM</title>" in html
    assert "홍길동 님의 프로젝트 현황" in html
    assert "아직 프로젝트가 없습니다" in html
    assert 'aria-current="page"' in html
    assert "/static/vendor/htmx.min.js" in html
    assert re.search(r"/static/app\.css\?v=[0-9a-f]{10}\"", html)  # 바뀌면 캐시 대신 새로 받음
    assert f"dpm {__version__}" in html


def test_정적_파일을_제공한다(client: TestClient) -> None:
    htmx = client.get("/static/vendor/htmx.min.js")
    css = client.get("/static/app.css")

    assert htmx.status_code == 200
    assert 'version:"2.0.4"' in htmx.text
    assert css.status_code == 200


def test_API_문서_화면은_열지_않는다(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_사용자_이름은_HTML_이스케이프된다() -> None:
    app = create_app(FakeServices(Settings(me=MeConfig(name="<script>x</script>"))))
    with TestClient(app, base_url=BASE_URL) as c:
        html = c.get("/").text

    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html


# ---------------------------------------------------------------- 보안 헤더


def test_보안_헤더가_붙는다(client: TestClient) -> None:
    headers = client.get("/").headers

    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"


def test_거부_응답에도_보안_헤더가_붙는다(client: TestClient) -> None:
    res = client.get("/", headers={"host": "evil.example"})

    assert res.status_code == 400
    assert res.headers["x-frame-options"] == "DENY"


# ---------------------------------------------------------------- Host 검사


@pytest.mark.parametrize(
    "host", ["127.0.0.1:8765", "localhost:8765", "127.0.0.1", "LOCALHOST:8765"]
)
def test_로컬_Host는_허용(client: TestClient, host: str) -> None:
    assert client.get("/healthz", headers={"host": host}).status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:8765", "192.168.0.10:8765", "127.0.0.1.evil.example", ""]
)
def test_다른_Host는_거부_DNS_rebinding(client: TestClient, host: str) -> None:
    res = client.get("/healthz", headers={"host": host})

    assert res.status_code == 400
    assert res.text == "허용되지 않은 Host"


# ---------------------------------------------------------------- CSRF


def test_첫_방문에_CSRF_쿠키를_발급한다(client: TestClient) -> None:
    res = client.get("/")

    cookie = res.headers["set-cookie"]
    assert cookie.startswith(f"{CSRF_COOKIE}=")
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert "Path=/" in cookie


def test_페이지_토큰은_쿠키와_같고_다시_발급하지_않는다(client: TestClient) -> None:
    token = csrf_token(client)

    assert client.cookies[CSRF_COOKIE] == token
    assert "set-cookie" not in client.get("/").headers


def test_토큰이_맞으면_변경_요청을_허용한다(client: TestClient) -> None:
    token = csrf_token(client)

    res = client.post("/_test/echo", headers={"x-csrf-token": token, "origin": SAME_ORIGIN})

    assert res.status_code == 200
    assert res.json() == {"ok": True}


def test_Origin_헤더가_없어도_토큰이_맞으면_허용(client: TestClient) -> None:
    token = csrf_token(client)

    assert client.post("/_test/echo", headers={"x-csrf-token": token}).status_code == 200


def test_토큰_헤더가_없으면_403(client: TestClient) -> None:
    csrf_token(client)

    res = client.post("/_test/echo", headers={"origin": SAME_ORIGIN})

    assert res.status_code == 403
    assert "CSRF" in res.text


def test_토큰이_다르면_403(client: TestClient) -> None:
    csrf_token(client)

    res = client.post("/_test/echo", headers={"x-csrf-token": "x" * 43})

    assert res.status_code == 403


def test_쿠키가_없으면_헤더만으로는_통과하지_못한다(app: FastAPI) -> None:
    with TestClient(app, base_url=BASE_URL) as fresh:
        res = fresh.post("/_test/echo", headers={"x-csrf-token": "a" * 43})

    assert res.status_code == 403


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_다른_변경_메서드도_CSRF_검사(client: TestClient, method: str) -> None:
    assert getattr(client, method)("/_test/echo").status_code == 403


# ---------------------------------------------------------------- Origin 검사


@pytest.mark.parametrize(
    "origin",
    [
        "http://evil.example",
        "http://127.0.0.1:3000",  # 같은 PC 의 다른 웹앱 (쿠키는 포트를 구분하지 않음)
        "http://localhost:8765",  # Host 와 다른 이름
        "https://127.0.0.1:8765",
        "null",
    ],
)
def test_다른_출처의_변경_요청은_토큰이_있어도_403(client: TestClient, origin: str) -> None:
    token = csrf_token(client)

    res = client.post("/_test/echo", headers={"x-csrf-token": token, "origin": origin})

    assert res.status_code == 403
    assert res.text == "허용되지 않은 출처"


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_Sec_Fetch_Site가_교차_출처면_403(client: TestClient, site: str) -> None:
    token = csrf_token(client)

    res = client.post("/_test/echo", headers={"x-csrf-token": token, "sec-fetch-site": site})

    assert res.status_code == 403


def test_Sec_Fetch_Site가_same_origin이면_허용(client: TestClient) -> None:
    token = csrf_token(client)

    res = client.post(
        "/_test/echo", headers={"x-csrf-token": token, "sec-fetch-site": "same-origin"}
    )

    assert res.status_code == 200


# ---------------------------------------------------------------- 조립


def test_Container가_웹_앱을_조립한다() -> None:
    container = Container(settings=Settings())
    with TestClient(container.web_app(), base_url=BASE_URL) as c:
        assert c.get("/healthz").status_code == 200
