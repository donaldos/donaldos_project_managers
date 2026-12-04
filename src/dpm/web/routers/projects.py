"""프로젝트 화면 — 목록·등록·수정·상세(이력)·보관·복원·완전 삭제·순서 이동.

라우터는 요청 → 서비스 호출 → 템플릿 연결만 한다. 검증·규칙은 domain/services 에 있다.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError, InvalidInputError
from dpm.domain.members import ProjectMember
from dpm.domain.projects import Priority, Project, ProjectDraft, ProjectStatus
from dpm.domain.traits import ProjectTraits
from dpm.web.deps import FormData, flash, hx_redirect, hx_refresh, render, services
from dpm.web.routers.members import members_context
from dpm.web.routers.traits import traits_context

router = APIRouter(prefix="/projects")

View = Literal["active", "archived"]


@router.get("", response_class=HTMLResponse)
def project_list(request: Request, view: View = "active", status: str = "") -> HTMLResponse:
    """status 가 비었거나 모르는 값이면 전체."""
    selected = ProjectStatus(status) if status in ProjectStatus.__members__.values() else None
    svc = services(request)
    items = svc.projects().find(archived=view == "archived", status=selected)
    return render(
        request,
        "projects/list.html",
        {
            "page": "projects",
            "view": view,
            "status": selected,
            "statuses": list(ProjectStatus),
            "projects": items,
            "org_names": _org_names(request),
            "can_move": view == "active" and selected is None,
        },
    )


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request) -> HTMLResponse:
    return _form_page(request, draft=ProjectDraft())


@router.post("", response_class=HTMLResponse)
def create(request: Request, form: FormData) -> Response:
    draft = _draft(form)
    try:
        project = services(request).projects().create(draft)
    except InvalidInputError as exc:
        return _form_partial(request, draft=draft, errors=exc.errors)
    return hx_redirect(f"/projects/{project.id}")


@router.get("/{project_id}", response_class=HTMLResponse)
def detail(request: Request, project_id: str) -> HTMLResponse:
    svc = services(request)
    project = svc.projects().get(project_id)
    org_names = _org_names(request)
    contact_names = {c.id: c.name for c in svc.contacts().find(archived=None)}
    history = svc.audit().history_of(
        project.id,
        [Project.AUDIT_ENTITY, ProjectMember.AUDIT_ENTITY, ProjectTraits.AUDIT_ENTITY],
    )
    return render(
        request,
        "projects/detail.html",
        {
            "page": "projects",
            "project": project,
            "org_names": org_names,
            "names": org_names | contact_names,
            "history": history,
        }
        | members_context(request, project)
        | traits_context(request, project),
    )


@router.get("/{project_id}/edit", response_class=HTMLResponse)
def edit_form(request: Request, project_id: str) -> HTMLResponse:
    project = services(request).projects().get(project_id)
    return _form_page(request, draft=ProjectDraft.of(project), project=project)


@router.post("/{project_id}", response_class=HTMLResponse)
def update(request: Request, project_id: str, form: FormData) -> Response:
    svc = services(request).projects()
    project = svc.get(project_id)
    draft = _draft(form)
    try:
        svc.update(project_id, draft)
    except InvalidInputError as exc:
        return _form_partial(request, draft=draft, errors=exc.errors, project=project)
    return hx_redirect(f"/projects/{project_id}")


@router.post("/{project_id}/archive", response_class=HTMLResponse)
def archive(request: Request, project_id: str) -> Response:
    try:
        services(request).projects().archive(project_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/projects/{project_id}")


@router.post("/{project_id}/restore", response_class=HTMLResponse)
def restore(request: Request, project_id: str) -> Response:
    try:
        services(request).projects().restore(project_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/projects/{project_id}")


@router.get("/{project_id}/delete", response_class=HTMLResponse)
def delete_confirm(request: Request, project_id: str) -> HTMLResponse:
    project = services(request).projects().get(project_id)
    return render(request, "delete.html", _delete_context(project))


@router.post("/{project_id}/delete", response_class=HTMLResponse)
def delete(request: Request, project_id: str, form: FormData) -> Response:
    svc = services(request).projects()
    project = svc.get(project_id)
    try:
        svc.delete(project_id, confirm=form.get("confirm", ""))
    except InvalidInputError as exc:
        context = _delete_context(project) | {"error": exc.errors.get("confirm", str(exc))}
        return render(request, "_confirm_delete.html", context)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect("/projects?view=archived")


@router.post("/{project_id}/move", response_class=HTMLResponse)
def move(request: Request, project_id: str, direction: Literal["up", "down"]) -> Response:
    services(request).projects().move(project_id, direction)
    return hx_refresh()


# ---------------------------------------------------------------- 도우미


def _draft(form: dict[str, str]) -> ProjectDraft:
    return ProjectDraft(
        code=form.get("code", ""),
        name=form.get("name", ""),
        org_id=form.get("org_id", ""),
        type=form.get("type", ""),
        status=form.get("status", ""),
        priority=form.get("priority", ""),
        start_date=form.get("start_date", ""),
        end_date=form.get("end_date", ""),
        description=form.get("description", ""),
        notion_url=form.get("notion_url", ""),
    )


def _org_names(request: Request) -> dict[str, str]:
    return {o.id: o.name for o in services(request).organizations().find(archived=None)}


def _form_context(
    request: Request,
    *,
    draft: ProjectDraft,
    errors: dict[str, str] | None = None,
    project: Project | None = None,
) -> dict[str, Any]:
    svc = services(request)
    # 사용 중인 조직 + (수정 중이면) 지금 연결된 보관 조직
    orgs = [
        o for o in svc.organizations().find(archived=None) if not o.archived or o.id == draft.org_id
    ]
    return {
        "page": "projects",
        "draft": draft,
        "errors": errors or {},
        "project": project,
        "action": f"/projects/{project.id}" if project else "/projects",
        "orgs": orgs,
        "types": svc.projects().types(),
        "statuses": list(ProjectStatus),
        "priorities": list(Priority),
    }


def _form_page(
    request: Request, *, draft: ProjectDraft, project: Project | None = None
) -> HTMLResponse:
    context = _form_context(request, draft=draft, project=project)
    return render(request, "projects/form.html", context)


def _form_partial(
    request: Request,
    *,
    draft: ProjectDraft,
    errors: dict[str, str],
    project: Project | None = None,
) -> HTMLResponse:
    context = _form_context(request, draft=draft, errors=errors, project=project)
    return render(request, "projects/_form.html", context)


def _delete_context(project: Project) -> dict[str, Any]:
    return {
        "page": "projects",
        "title": f"프로젝트 삭제 — {project.code}",
        "subject": f"{project.code} · {project.name}",
        "expected_label": "프로젝트 코드",
        "expected": project.code,
        "action": f"/projects/{project.id}/delete",
        "cancel_url": f"/projects/{project.id}",
        "archived": project.archived,
        "error": None,
    }
