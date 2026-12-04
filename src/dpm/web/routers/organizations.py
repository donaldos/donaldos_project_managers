"""조직(회사) 화면 — 목록·등록·수정·상세(연결된 프로젝트, 이력)·보관·복원·완전 삭제."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError, InvalidInputError
from dpm.domain.organizations import Organization, OrganizationDraft, OrgKind
from dpm.web.deps import FormData, flash, hx_redirect, render, services

router = APIRouter(prefix="/organizations")


@router.get("", response_class=HTMLResponse)
def organization_list(
    request: Request, view: Literal["active", "archived"] = "active"
) -> HTMLResponse:
    orgs = services(request).organizations().find(archived=view == "archived")
    return render(
        request,
        "organizations/list.html",
        {"page": "organizations", "view": view, "orgs": orgs},
    )


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request) -> HTMLResponse:
    return render(request, "organizations/form.html", _form_context(OrganizationDraft()))


@router.post("", response_class=HTMLResponse)
def create(request: Request, form: FormData) -> Response:
    draft = _draft(form)
    try:
        org = services(request).organizations().create(draft)
    except InvalidInputError as exc:
        return render(request, "organizations/_form.html", _form_context(draft, exc.errors))
    return hx_redirect(f"/organizations/{org.id}")


@router.get("/{org_id}", response_class=HTMLResponse)
def detail(request: Request, org_id: str) -> HTMLResponse:
    svc = services(request)
    org = svc.organizations().get(org_id)
    return render(
        request,
        "organizations/detail.html",
        {
            "page": "organizations",
            "org": org,
            "projects": svc.projects().find(archived=None, org_id=org.id),
            "contacts": svc.contacts().find(archived=None, org_id=org.id),
            "history": svc.audit().history(Organization.AUDIT_ENTITY, org.id),
        },
    )


@router.get("/{org_id}/edit", response_class=HTMLResponse)
def edit_form(request: Request, org_id: str) -> HTMLResponse:
    org = services(request).organizations().get(org_id)
    return render(
        request, "organizations/form.html", _form_context(OrganizationDraft.of(org), org=org)
    )


@router.post("/{org_id}", response_class=HTMLResponse)
def update(request: Request, org_id: str, form: FormData) -> Response:
    svc = services(request).organizations()
    org = svc.get(org_id)
    draft = _draft(form)
    try:
        svc.update(org_id, draft)
    except InvalidInputError as exc:
        return render(
            request, "organizations/_form.html", _form_context(draft, exc.errors, org=org)
        )
    return hx_redirect(f"/organizations/{org_id}")


@router.post("/{org_id}/archive", response_class=HTMLResponse)
def archive(request: Request, org_id: str) -> Response:
    try:
        services(request).organizations().archive(org_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/organizations/{org_id}")


@router.post("/{org_id}/restore", response_class=HTMLResponse)
def restore(request: Request, org_id: str) -> Response:
    try:
        services(request).organizations().restore(org_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/organizations/{org_id}")


@router.get("/{org_id}/delete", response_class=HTMLResponse)
def delete_confirm(request: Request, org_id: str) -> HTMLResponse:
    org = services(request).organizations().get(org_id)
    return render(request, "delete.html", _delete_context(org))


@router.post("/{org_id}/delete", response_class=HTMLResponse)
def delete(request: Request, org_id: str, form: FormData) -> Response:
    svc = services(request).organizations()
    org = svc.get(org_id)
    try:
        svc.delete(org_id, confirm=form.get("confirm", ""))
    except InvalidInputError as exc:
        context = _delete_context(org) | {"error": exc.errors.get("confirm", str(exc))}
        return render(request, "_confirm_delete.html", context)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect("/organizations?view=archived")


# ---------------------------------------------------------------- 도우미


def _draft(form: dict[str, str]) -> OrganizationDraft:
    return OrganizationDraft(
        name=form.get("name", ""),
        kind=form.get("kind", ""),
        domains=form.get("domains", ""),
        note=form.get("note", ""),
    )


def _form_context(
    draft: OrganizationDraft,
    errors: dict[str, str] | None = None,
    *,
    org: Organization | None = None,
) -> dict[str, Any]:
    return {
        "page": "organizations",
        "draft": draft,
        "errors": errors or {},
        "org": org,
        "action": f"/organizations/{org.id}" if org else "/organizations",
        "kinds": list(OrgKind),
    }


def _delete_context(org: Organization) -> dict[str, Any]:
    return {
        "page": "organizations",
        "title": f"조직 삭제 — {org.name}",
        "subject": org.name,
        "expected_label": "조직 이름",
        "expected": org.name,
        "action": f"/organizations/{org.id}/delete",
        "cancel_url": f"/organizations/{org.id}",
        "archived": org.archived,
        "error": None,
    }
