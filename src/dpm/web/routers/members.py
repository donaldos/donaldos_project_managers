"""프로젝트 멤버 — 프로젝트 상세 화면 안의 '멤버' 영역(#members)을 HTMX 로 바꿔 그린다."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError, InvalidInputError
from dpm.domain.members import ProjectRole
from dpm.domain.projects import Project
from dpm.web.deps import FormData, flash, render, services

router = APIRouter(prefix="/projects/{project_id}/members")


def members_context(
    request: Request,
    project: Project,
    *,
    errors: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    """멤버 영역을 그리는 데 필요한 값 (상세 화면과 HTMX 응답이 함께 쓴다)."""
    svc = services(request)
    contacts = {c.id: c for c in svc.contacts().find(archived=None)}
    orgs = {o.id: o for o in svc.organizations().find(archived=None)}
    rows = []
    for m in svc.members().of_project(project.id):
        contact = contacts.get(m.contact_id)
        org = orgs.get(contact.org_id) if contact and contact.org_id else None
        rows.append({"member": m, "contact": contact, "org": org})
    return {
        "project": project,
        "members": rows,
        "roles": list(ProjectRole),
        "member_errors": errors or {},
        "member_form": form or {},
    }


def _section(
    request: Request,
    project_id: str,
    *,
    errors: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> HTMLResponse:
    project = services(request).projects().get(project_id)
    context = members_context(request, project, errors=errors, form=form)
    return render(request, "projects/_members.html", context)


@router.post("", response_class=HTMLResponse)
def add(request: Request, project_id: str, form: FormData) -> Response:
    try:
        services(request).members().add(project_id, form.get("contact", ""), form.get("role", ""))
    except InvalidInputError as exc:
        return _section(request, project_id, errors=exc.errors, form=form)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return _section(request, project_id)


@router.post("/{contact_id}/role", response_class=HTMLResponse)
def change_role(request: Request, project_id: str, contact_id: str, form: FormData) -> Response:
    try:
        services(request).members().change_role(project_id, contact_id, form.get("role", ""))
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return _section(request, project_id)


@router.post("/{contact_id}/remove", response_class=HTMLResponse)
def remove(request: Request, project_id: str, contact_id: str) -> Response:
    try:
        services(request).members().remove(project_id, contact_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return _section(request, project_id)
