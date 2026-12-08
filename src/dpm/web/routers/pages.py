"""화면 라우터 — 대시보드.

지금은 있는 데이터(프로젝트·미분류 메일·캘린더 일정 7일)만 보여 준다. 이슈·할 일 카드는
3~4단계에서 채우고, 프로젝트 카드·필터는 6-1 에서 다시 만든다.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dpm.domain.projects import ProjectStatus
from dpm.web.deps import render, services

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    svc = services(request)
    projects = svc.projects().find(archived=False)
    return render(
        request,
        "dashboard.html",
        {
            "page": "dashboard",
            "me_name": svc.profile().get().name,
            "projects": projects,
            "active_count": sum(1 for p in projects if p.status is ProjectStatus.ACTIVE),
            "org_names": {o.id: o.name for o in svc.organizations().find(archived=None)},
            "unclassified_count": svc.mail_query().unclassified_count(),
            "week": svc.calendar().week(),
        },
    )
