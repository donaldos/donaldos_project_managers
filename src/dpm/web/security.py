"""로컬 전용 웹 서버 보안 미들웨어 (순수 ASGI).

1. `SecurityHeadersMiddleware` — CSP·클릭재킹 방지 등 응답 헤더
2. `LocalHostGuard` — Host 는 127.0.0.1/localhost 만 (DNS rebinding 방어),
   변경 요청은 Origin 이 요청 Host 와 같아야 함 (포트까지 — 같은 PC 의 다른 웹앱 차단)
3. `CsrfMiddleware` — double-submit: 쿠키 값과 `X-CSRF-Token` 헤더가 같아야 함.
   토큰은 `request.state.csrf_token` 으로 템플릿에 전달하고, HTMX 가 헤더로 보낸다.

등록 순서: create_app 에서 바깥쪽부터 헤더 → Host/Origin → CSRF.
"""

from __future__ import annotations

import hmac
import re
import secrets

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

ALLOWED_HOSTNAMES = frozenset({"127.0.0.1", "localhost"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})

CSRF_COOKIE = "dpm_csrf"
CSRF_HEADER = "x-csrf-token"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")  # secrets.token_urlsafe(32)

SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
}


def hostname_of(host_header: str) -> str:
    """'127.0.0.1:8765' → '127.0.0.1'. 소문자로."""
    return host_header.rsplit(":", 1)[0].lower() if host_header else ""


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in SECURITY_HEADERS.items():
                    headers.setdefault(key, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class LocalHostGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if hostname_of(host) not in ALLOWED_HOSTNAMES:
            await PlainTextResponse("허용되지 않은 Host", status_code=400)(scope, receive, send)
            return

        method = scope.get("method", "GET")
        if method not in SAFE_METHODS and not _same_origin(headers, host):
            await PlainTextResponse("허용되지 않은 출처", status_code=403)(scope, receive, send)
            return

        await self.app(scope, receive, send)


def _same_origin(headers: Headers, host: str) -> bool:
    fetch_site = headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in ALLOWED_FETCH_SITES:
        return False
    origin = headers.get("origin")
    if origin is None:
        return True  # 브라우저가 아닌 클라이언트 — CSRF 토큰 검사가 막는다
    return origin.lower() == f"http://{host.lower()}"


class CsrfMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        conn = HTTPConnection(scope)
        cookie_token = conn.cookies.get(CSRF_COOKIE, "")
        is_new = not _TOKEN_RE.fullmatch(cookie_token)
        token = secrets.token_urlsafe(32) if is_new else cookie_token
        scope.setdefault("state", {})["csrf_token"] = token

        if scope["method"] not in SAFE_METHODS:
            sent = conn.headers.get(CSRF_HEADER, "")
            if is_new or not hmac.compare_digest(sent.encode(), token.encode()):
                await PlainTextResponse(
                    "CSRF 토큰이 없거나 맞지 않습니다. 페이지를 새로 고친 뒤 다시 시도하세요.",
                    status_code=403,
                )(scope, receive, send)
                return

        if not is_new:
            await self.app(scope, receive, send)
            return

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append(
                    "set-cookie",
                    f"{CSRF_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict",
                )
            await send(message)

        await self.app(scope, receive, send_with_cookie)
