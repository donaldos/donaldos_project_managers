"""메일 화면 (2-8) — 스레드 목록·검색·필터(프로젝트·미분류 포함), 스레드 상세와 분류 근거,
본문 보기, 원문 내려받기, 지금 다시 분류(2-4). 메일함은 읽기만 한다."""

from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import MailSourceError
from dpm.domain.mail_query import PERIODS, MailFilter
from dpm.web.deps import flash, render, services

router = APIRouter(prefix="/mails")


@router.get("", response_class=HTMLResponse)
def mail_list(
    request: Request,
    q: str = "",
    sender: str = "",
    days: str = "",
    awaiting: str = "",
    project: str = "",
    unclassified: str = "",
    page: str = "",
) -> HTMLResponse:
    flt = MailFilter.of(
        query=q,
        sender=sender,
        days=days,
        awaiting=awaiting,
        project=project,
        unclassified=unclassified,
        page=page,
    )
    svc = services(request).mail_query()
    result = svc.threads(flt)
    return render(
        request,
        "mails/list.html",
        {
            "page": "mails",
            "result": result,
            "flt": flt,
            "periods": PERIODS,
            "projects": svc.active_projects(),
            "names": svc.project_names(),
            "total": svc.total() if not flt.active else None,
            "prev_url": _page_url(flt, flt.page - 1) if flt.page > 1 else None,
            "next_url": _page_url(flt, flt.page + 1) if result.has_more else None,
        },
    )


@router.post("/classify")
def classify(request: Request) -> Response:
    """바뀐 스레드를 지금 규칙 분류한다 (규칙을 고친 뒤 다음 수집을 기다리지 않고)."""
    report = services(request).mail_classify().run()
    return flash(request, report.summary() + " — 새로고침하면 반영됩니다", kind="success")


@router.get("/threads/{thread_id}", response_class=HTMLResponse)
def thread_detail(request: Request, thread_id: str) -> HTMLResponse:
    svc = services(request).mail_query()
    summary = svc.thread(thread_id)
    return render(
        request,
        "mails/thread.html",
        {"page": "mails", "t": summary, "names": svc.project_names()},
    )


@router.get("/{mail_id}/body", response_class=HTMLResponse)
def mail_body(request: Request, mail_id: str) -> HTMLResponse:
    try:
        body = services(request).mail_query().body(mail_id)
    except MailSourceError as exc:
        return render(request, "mails/_body.html", {"error": str(exc)})
    return render(request, "mails/_body.html", {"body": body})


@router.get("/{mail_id}/original")
def mail_original(request: Request, mail_id: str) -> Response:
    """원문 eml 을 파일로 내려받는다 (브라우저에서 열지 않음 — 메일 프로그램으로 열기)."""
    try:
        name, data = services(request).mail_query().original(mail_id)
    except MailSourceError as exc:
        return render(request, "error.html", {"message": str(exc)}, status=404)
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"
    return Response(
        data,
        media_type="message/rfc822",
        headers={"Content-Disposition": disposition, "Cache-Control": "no-store"},
    )


def _page_url(flt: MailFilter, page: int) -> str:
    params = {
        "q": flt.query,
        "sender": flt.sender,
        "days": str(flt.days) if flt.days else "",
        "awaiting": "1" if flt.awaiting else "",
        "project": flt.project,
        "unclassified": "1" if flt.unclassified else "",
        "page": str(page) if page > 1 else "",
    }
    return "/mails?" + urlencode({k: v for k, v in params.items() if v})
