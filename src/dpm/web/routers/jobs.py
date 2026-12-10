"""주기 작업 상태 (2-9) — 화면 위쪽 실패 배지와 작업 기록 화면."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dpm.domain.jobs import JobState
from dpm.web.deps import render, services

router = APIRouter(prefix="/jobs")


@router.get("", response_class=HTMLResponse)
def jobs(request: Request) -> HTMLResponse:
    svc = services(request).job_status()
    return render(
        request,
        "jobs.html",
        {"page": "jobs", "health": svc.health(), "runs": svc.recent(), "labels": svc.labels()},
    )


@router.get("/alert", response_class=HTMLResponse)
def alert(request: Request) -> HTMLResponse:
    """모든 화면 위쪽에서 불러 가는 배지 (HTMX, 1분마다)."""
    svc = services(request).job_status()
    health = svc.health()
    return render(
        request,
        "_jobs_alert.html",
        {
            "healthy": any(h.state == JobState.OK for h in health),
            "problems": [h for h in health if h.problem],
        },
    )
