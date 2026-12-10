"""메일 화면 (2-8) — 스레드 목록·검색·필터(프로젝트·미분류 포함), 스레드 상세와 분류 근거,
본문 보기, 원문 내려받기, 지금 다시 분류(2-4), 처리 기록(ADR 0013). 메일함은 읽기만 한다."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from dpm.core.errors import DpmError, MailSourceError
from dpm.domain.errors import DomainError
from dpm.domain.mail_handling import NOTE_MAX, HandlingStatus, ResolutionMethod
from dpm.domain.mail_query import PERIODS, MailFilter
from dpm.web.deps import FormData, flash, hx_redirect, render, services

router = APIRouter(prefix="/mails")


@router.get("", response_class=HTMLResponse)
def mail_list(
    request: Request,
    q: str = "",
    sender: str = "",
    days: str = "",
    awaiting: str = "",
    status: str = "",
    project: str = "",
    unclassified: str = "",
    page: str = "",
) -> HTMLResponse:
    flt = MailFilter.of(
        query=q,
        sender=sender,
        days=days,
        awaiting=awaiting,
        status=status,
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
            "statuses": list(HandlingStatus),
            "projects": svc.active_projects(),
            "names": svc.project_names(),
            "unclassified_count": svc.unclassified_count(),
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


@router.get("/unclassified", response_class=HTMLResponse)
def unclassified(request: Request, page: str = "") -> HTMLResponse:
    """미분류함 (2-7) — 업무인데 프로젝트가 없는 스레드를 하나씩 지정한다."""
    number = MailFilter.of(page=page).page
    svc = services(request).mail_query()
    result = svc.unclassified(number)
    return render(
        request,
        "mails/unclassified.html",
        {
            "page": "mails",
            "result": result,
            "count": svc.unclassified_count(),
            "projects": svc.active_projects(),
            "names": svc.project_names(),
            "prev_url": f"/mails/unclassified?page={number - 1}" if number > 1 else None,
            "next_url": f"/mails/unclassified?page={number + 1}" if result.has_more else None,
        },
    )


@router.get("/threads/{thread_id}", response_class=HTMLResponse)
def thread_detail(request: Request, thread_id: str) -> HTMLResponse:
    svc = services(request).mail_query()
    summary = svc.thread(thread_id)
    digest = services(request).mail_digest()
    accounts = {m.account for m in summary.mails}
    return render(
        request,
        "mails/thread.html",
        {
            "page": "mails",
            "t": summary,
            "names": svc.project_names(),
            "projects": svc.active_projects(),
            "statuses": list(HandlingStatus),
            "methods": list(ResolutionMethod),
            "note_max": NOTE_MAX,
            "handling_history": services(request).mail_handling().history(thread_id),
            "digests": digest.of_thread(thread_id),
            "digest_blocked": {a: digest.blocked_reason(a) for a in accounts},
            "sends_body": digest.sends_body,
            "todo_suggestions": services(request).suggestions().of_thread(thread_id),
        },
    )


# ---------------------------------------------------------------- AI 정리 (ADR 0014)


@router.post("/{mail_id}/digest", response_class=HTMLResponse)
def make_digest(request: Request, mail_id: str, form: FormData) -> Response:
    """받은 메일 한 통을 Claude 로 정리하고 그 자리(정리 블록)를 바꾼다. force = 다시 정리."""
    svc = services(request).mail_digest()
    try:
        digest, thread_id = svc.digest(mail_id, force=form.get("force") == "1")
        mail = services(request).mail_query().mail(mail_id)
    except (DomainError, DpmError) as exc:
        # 버튼 바로 옆에 — 이전 정리 결과는 그대로 둔다
        return flash(request, str(exc), target=f"#digest-error-{mail_id}")
    sg = services(request).suggestions().of_thread(thread_id).get(mail_id)
    return render(
        request,
        "mails/_digest.html",
        {"m": mail, "d": digest, "blocked": None, "sends_body": svc.sends_body, "sg": sg},
    )


# ---------------------------------------------------------------- 처리 기록 (ADR 0013)


@router.post("/{mail_id}/handling", response_class=HTMLResponse)
def record_handling(request: Request, mail_id: str, form: FormData) -> Response:
    """받은 메일 한 통의 응답 대기·검토 중·완료(+ 완료 방법·메모)를 기록한다."""
    try:
        _, thread_id = (
            services(request)
            .mail_handling()
            .record(
                mail_id,
                status=form.get("status", ""),
                method=form.get("method", ""),
                note=form.get("note", ""),
            )
        )
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/mails/threads/{thread_id}#mail-{mail_id}")


@router.get("/{mail_id}/thread")
def mail_in_thread(request: Request, mail_id: str) -> Response:
    """메일 한 통 → 그 스레드 화면의 그 메일 위치 (변경 이력 화면의 링크)."""
    thread_id = services(request).mail_query().mail(mail_id).thread_id
    return RedirectResponse(f"/mails/threads/{thread_id}#mail-{mail_id}", status_code=303)


# ---------------------------------------------------------------- 수동 지정 (2-7)


@router.post("/threads/{thread_id}/assign", response_class=HTMLResponse)
def assign(request: Request, thread_id: str, form: FormData) -> Response:
    svc = services(request).mail_classify()
    return _decided(
        request, thread_id, form, lambda: svc.assign(thread_id, form.get("project", ""))
    )


@router.post("/threads/{thread_id}/not-work", response_class=HTMLResponse)
def not_work(request: Request, thread_id: str, form: FormData) -> Response:
    svc = services(request).mail_classify()
    return _decided(request, thread_id, form, lambda: svc.mark_not_work(thread_id))


@router.post("/threads/{thread_id}/unassign", response_class=HTMLResponse)
def unassign(request: Request, thread_id: str, form: FormData) -> Response:
    svc = services(request).mail_classify()
    return _decided(request, thread_id, form, lambda: svc.unassign(thread_id))


def _decided(
    request: Request, thread_id: str, form: dict[str, str], action: Callable[[], object]
) -> Response:
    """지정 결과: 미분류함 한 줄이면 그 줄을 지우고(빈 응답), 스레드 화면이면 다시 연다."""
    try:
        action()
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    if form.get("inbox"):
        return HTMLResponse("")
    return hx_redirect(f"/mails/threads/{thread_id}")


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
        "status": flt.status,
        "project": flt.project,
        "unclassified": "1" if flt.unclassified else "",
        "page": str(page) if page > 1 else "",
    }
    return "/mails?" + urlencode({k: v for k, v in params.items() if v})
