"""FastAPI 앱 팩토리.

서비스는 `WebServices`(bootstrap.Container)로 받는다. 업무 로직은 서비스에 두고,
라우터는 요청을 서비스 호출과 템플릿으로 연결만 한다.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dpm import __version__
from dpm.core.config import Settings
from dpm.core.errors import NotFoundError
from dpm.services.audit import AuditService
from dpm.services.calendar import CalendarService
from dpm.services.contacts import ContactService
from dpm.services.inbox import InboxService
from dpm.services.jobs import JobStatusService
from dpm.services.mail_classify import MailClassifyService
from dpm.services.mail_digest import MailDigestService
from dpm.services.mail_handling import MailHandlingService
from dpm.services.mail_query import MailQueryService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.profile import ProfileService
from dpm.services.projects import ProjectService
from dpm.services.suggestions import SuggestionService
from dpm.services.todos import TodoService
from dpm.services.traits import ProjectTraitService
from dpm.services.transfer import TransferService
from dpm.web import present
from dpm.web.deps import render
from dpm.web.routers import (
    contacts,
    health,
    history,
    inbox,
    jobs,
    mails,
    members,
    organizations,
    pages,
    profile,
    projects,
    todos,
    traits,
    transfer,
)
from dpm.web.security import CsrfMiddleware, LocalHostGuard, SecurityHeadersMiddleware

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


class WebServices(Protocol):
    """웹 계층이 쓰는 서비스 모음."""

    def settings(self) -> Settings: ...

    def projects(self) -> ProjectService: ...

    def organizations(self) -> OrganizationService: ...

    def contacts(self) -> ContactService: ...

    def members(self) -> ProjectMemberService: ...

    def traits(self) -> ProjectTraitService: ...

    def transfer(self) -> TransferService: ...

    def profile(self) -> ProfileService: ...

    def audit(self) -> AuditService: ...

    def mail_query(self) -> MailQueryService: ...

    def mail_classify(self) -> MailClassifyService: ...

    def mail_handling(self) -> MailHandlingService: ...

    def mail_digest(self) -> MailDigestService: ...

    def calendar(self) -> CalendarService: ...

    def job_status(self) -> JobStatusService: ...

    def todos(self) -> TodoService: ...

    def suggestions(self) -> SuggestionService: ...

    def inbox(self) -> InboxService: ...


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
    # 정적 파일 주소 뒤에 붙여, 파일이 바뀌면 브라우저가 캐시 대신 새로 받게 한다
    templates.env.globals["asset_stamp"] = _asset_stamp(STATIC_DIR)
    templates.env.globals.update(
        changes=present.changes,
        action_label=present.action_label,
        entity_label=present.entity_label,
        entity_url=present.entity_url,
        period=present.period,
    )
    templates.env.filters["local_dt"] = present.local_dt
    templates.env.filters["file_size"] = present.file_size
    templates.env.filters["job_error"] = present.job_error
    return templates


def _asset_stamp(directory: Path) -> str:
    """정적 파일 내용의 짧은 지문. 서버를 다시 띄울 때 한 번만 계산한다."""
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


async def _not_found(request: Request, exc: Exception) -> HTMLResponse:
    return render(request, "error.html", {"message": str(exc)}, status=404)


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
    app.include_router(projects.router)
    app.include_router(members.router)
    app.include_router(traits.router)
    app.include_router(organizations.router)
    app.include_router(contacts.router)
    app.include_router(history.router)
    app.include_router(profile.router)
    app.include_router(transfer.router)
    app.include_router(mails.router)
    app.include_router(jobs.router)
    app.include_router(todos.router)
    app.include_router(inbox.router)
    app.add_exception_handler(NotFoundError, _not_found)
    return app
