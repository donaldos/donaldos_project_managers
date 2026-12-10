"""메일 처리함 (ADR 0016) — 카드 한 장에서 AI 정리 읽기·할 일 등록·처리 기록·프로젝트 지정.

카드의 버튼은 그 카드만 다시 그린다. 처리함에서 빠지면(완료·업무 아님) 빈 응답으로 카드를 지운다.
할 일 등록·무시는 제안함과 같은 주소(/suggestions/...)를 쓴다.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError
from dpm.domain.mail_handling import NOTE_MAX, ResolutionMethod
from dpm.domain.todos import TodoOwner
from dpm.services.inbox import InboxCard
from dpm.web.deps import FormData, flash, render, services

router = APIRouter(prefix="/inbox")


def _context(request: Request) -> dict[str, object]:
    svc = services(request)
    projects = svc.projects().find()
    digest = svc.mail_digest()
    accounts = [a.name for a in svc.settings().mail.accounts]
    return {
        "projects": projects,
        "names": {p.id: f"{p.code} · {p.name}" for p in projects},
        "methods": list(ResolutionMethod),
        "owners": list(TodoOwner),
        "note_max": NOTE_MAX,
        "blocked": {a: digest.blocked_reason(a) for a in accounts},
        "sends_body": digest.sends_body,
    }


@router.get("", response_class=HTMLResponse)
def inbox(request: Request) -> HTMLResponse:
    cards, total = services(request).inbox().cards()
    digest = services(request).mail_digest()
    return render(
        request,
        "inbox/index.html",
        {
            "page": "inbox",
            "cards": cards,
            "total": total,
            "spent": digest.spent_today(),
            "budget": digest.daily_budget,
            "auto": services(request).settings().ai.digest_auto,
            **_context(request),
        },
    )


@router.get("/badge", response_class=HTMLResponse)
def badge(request: Request) -> HTMLResponse:
    """메뉴 '처리함' 옆 숫자 (HTMX, 1분마다)."""
    count = services(request).inbox().count()
    return HTMLResponse(f'<span class="badge badge-count">{count}</span>' if count else "")


@router.post("/{mail_id}/digest", response_class=HTMLResponse)
def digest(request: Request, mail_id: str, form: FormData) -> Response:
    svc = services(request).mail_digest()
    return _act(request, mail_id, lambda: svc.digest(mail_id, force=form.get("force") == "1"))


@router.post("/{mail_id}/handling", response_class=HTMLResponse)
def handling(request: Request, mail_id: str, form: FormData) -> Response:
    """검토 중이면 카드가 아래로, 완료면 처리함에서 빠진다."""
    svc = services(request).mail_handling()
    return _act(
        request,
        mail_id,
        lambda: svc.record(
            mail_id,
            status=form.get("status", ""),
            method=form.get("method", ""),
            note=form.get("note", ""),
        ),
    )


@router.post("/{mail_id}/project", response_class=HTMLResponse)
def project(request: Request, mail_id: str, form: FormData) -> Response:
    """프로젝트를 고르면 스레드에 지정, 빈 값이면 업무 아님(처리함에서 빠짐)."""
    svc = services(request)
    project_id = form.get("project", "")

    def run() -> object:
        thread_id = svc.mail_query().mail(mail_id).thread_id
        if project_id:
            return svc.mail_classify().assign(thread_id, project_id)
        return svc.mail_classify().mark_not_work(thread_id)

    return _act(request, mail_id, run)


def _act(request: Request, mail_id: str, action: Callable[[], object]) -> Response:
    """카드 버튼 하나 — 성공하면 그 카드를 다시 그리고(빠졌으면 지우고), 실패하면 카드 안에 오류."""
    try:
        action()
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc), target=f"#card-error-{mail_id}")
    card = services(request).inbox().card(mail_id)
    return _card(request, card)


def _card(request: Request, card: InboxCard | None) -> HTMLResponse:
    if card is None:
        return HTMLResponse("")
    return render(request, "inbox/_card.html", {"c": card, **_context(request)})
