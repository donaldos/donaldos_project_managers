"""화면 라우터."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

if TYPE_CHECKING:
    from fastapi.templating import Jinja2Templates

    from dpm.web.app import WebServices

router = APIRouter()


def _templates(request: Request) -> Jinja2Templates:
    templates: Jinja2Templates = request.app.state.templates
    return templates


def _services(request: Request) -> WebServices:
    services: WebServices = request.app.state.services
    return services


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    me = _services(request).profile().get()
    return _templates(request).TemplateResponse(
        request, "dashboard.html", {"page": "dashboard", "me_name": me.name}
    )
