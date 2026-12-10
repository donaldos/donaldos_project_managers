"""Todo 목록 (4-1) 과 AI 제안함 (4-2, ADR 0015)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError
from dpm.domain.projects import Priority
from dpm.domain.todos import NOTE_MAX, TITLE_MAX, TodoFilter, TodoOwner, TodoStatus
from dpm.web.deps import FormData, flash, hx_redirect, hx_refresh, render, services

router = APIRouter()


def _choices(request: Request) -> dict[str, object]:
    """할 일 폼의 선택지 — 담당·우선순위·프로젝트."""
    projects = services(request).projects().find()
    return {
        "owners": list(TodoOwner),
        "priorities": list(Priority),
        "projects": projects,
        "project_names": {p.id: f"{p.code} · {p.name}" for p in projects},
        "title_max": TITLE_MAX,
        "note_max": NOTE_MAX,
    }


# ---------------------------------------------------------------- Todo (4-1)


@router.get("/todos", response_class=HTMLResponse)
def todo_list(
    request: Request, status: str = "", owner: str = "", project: str = ""
) -> HTMLResponse:
    flt = TodoFilter.of(status=status, owner=owner, project=project)
    svc = services(request).todos()
    all_projects = services(request).projects().find(archived=None)
    return render(
        request,
        "todos/list.html",
        {
            "page": "todos",
            "items": svc.find(flt),
            "flt": flt,
            "raw_status": status,
            "statuses": list(TodoStatus),
            "today": svc.today(),
            "pending": services(request).suggestions().count_pending(),
            **_choices(request),
            # 보관한 프로젝트의 할 일도 이름이 보이게
            "names": {p.id: f"{p.code} · {p.name}" for p in all_projects},
        },
    )


@router.post("/todos", response_class=HTMLResponse)
def todo_create(request: Request, form: FormData) -> Response:
    try:
        services(request).todos().create(form)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_refresh()


@router.get("/todos/{todo_id}", response_class=HTMLResponse)
def todo_edit(request: Request, todo_id: str) -> HTMLResponse:
    todo = services(request).todos().get(todo_id)
    history = services(request).audit().history(todo.AUDIT_ENTITY, todo_id)
    return render(
        request,
        "todos/edit.html",
        {"page": "todos", "todo": todo, "history": history, **_choices(request)},
    )


@router.post("/todos/{todo_id}", response_class=HTMLResponse)
def todo_update(request: Request, todo_id: str, form: FormData) -> Response:
    try:
        services(request).todos().update(todo_id, form)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect("/todos")


@router.post("/todos/{todo_id}/status", response_class=HTMLResponse)
def todo_status(request: Request, todo_id: str, form: FormData) -> Response:
    """완료·취소·다시 열기 — 목록을 다시 그린다."""
    try:
        services(request).todos().set_status(todo_id, form.get("status", ""))
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_refresh()


# ---------------------------------------------------------------- AI 제안함 (4-2)


@router.get("/suggestions", response_class=HTMLResponse)
def inbox(request: Request) -> HTMLResponse:
    return render(
        request,
        "suggestions/inbox.html",
        {
            "page": "suggestions",
            "items": services(request).suggestions().inbox(),
            **_choices(request),
        },
    )


@router.get("/suggestions/badge", response_class=HTMLResponse)
def badge(request: Request) -> HTMLResponse:
    """메뉴 '제안함' 옆 숫자 (HTMX, 1분마다)."""
    count = services(request).suggestions().count_pending()
    return HTMLResponse(f'<span class="badge badge-count">{count}</span>' if count else "")


@router.post("/suggestions/{suggestion_id}/accept", response_class=HTMLResponse)
def accept(request: Request, suggestion_id: str, form: FormData) -> Response:
    """제안 → Todo 등록. 그 줄을 '등록함' 으로 바꾼다."""
    try:
        todo = services(request).suggestions().accept_todo(suggestion_id, form)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc), target=f"#sg-error-{suggestion_id}")
    return render(request, "suggestions/_done.html", {"todo": todo, "dismissed": False})


@router.post("/suggestions/{suggestion_id}/dismiss", response_class=HTMLResponse)
def dismiss(request: Request, suggestion_id: str) -> Response:
    try:
        services(request).suggestions().dismiss(suggestion_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc), target=f"#sg-error-{suggestion_id}")
    return render(request, "suggestions/_done.html", {"todo": None, "dismissed": True})
