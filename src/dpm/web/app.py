"""FastAPI 앱 팩토리.

서비스는 `WebServices`(bootstrap.Container)로 받는다. 업무 로직은 서비스에 두고,
라우터는 요청을 서비스 호출과 템플릿으로 연결만 한다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dpm import __version__
from dpm.core.config import Settings
from dpm.web.routers import health, pages
from dpm.web.security import CsrfMiddleware, LocalHostGuard, SecurityHeadersMiddleware

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


class WebServices(Protocol):
    """웹 계층이 쓰는 서비스 모음."""

    def settings(self) -> Settings: ...


class Lifecycle(Protocol):
    """서버 시작·종료에 맞춰 함께 켜고 끄는 구성 요소 (예: 스케줄러)."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


def _lifespan(
    components: Sequence[Lifecycle],
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        started: list[Lifecycle] = []
        try:
            for component in components:
                component.start()
                started.append(component)
            yield
        finally:
            for component in reversed(started):
                component.stop()

    return lifespan


def create_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    templates.env.globals["app_version"] = __version__
    return templates


def create_app(services: WebServices, *, lifecycle: Sequence[Lifecycle] = ()) -> FastAPI:
    app = FastAPI(
        title="DPM",
        version=__version__,
        lifespan=_lifespan(lifecycle),
        docs_url=None,  # 로컬 앱 — API 문서 화면은 열지 않는다
        redoc_url=None,
        openapi_url=None,
    )
    app.state.services = services
    app.state.templates = create_templates()

    # add_middleware 는 나중에 추가한 것이 바깥쪽: 헤더 → Host/Origin → CSRF → 앱
    app.add_middleware(CsrfMiddleware)
    app.add_middleware(LocalHostGuard)
    app.add_middleware(SecurityHeadersMiddleware)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(health.router)
    app.include_router(pages.router)
    return app
