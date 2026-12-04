"""담당자 화면 — 목록(검색)·등록·수정·상세(이력)·보관·복원·완전 삭제, 자동완성 조각."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.contacts import Contact, ContactDraft
from dpm.domain.errors import DomainError, InvalidInputError
from dpm.domain.organizations import Organization
from dpm.web.deps import FormData, flash, hx_redirect, render, services

router = APIRouter(prefix="/contacts")


@router.get("", response_class=HTMLResponse)
def contact_list(
    request: Request, view: Literal["active", "archived"] = "active", q: str = ""
) -> HTMLResponse:
    """검색어가 있으면 사용 중 담당자에서 이름·이메일로 찾는다."""
    svc = services(request).contacts()
    query = q.strip()
    items = svc.search(query, limit=200) if query else svc.find(archived=view == "archived")
    return render(
        request,
        "contacts/list.html",
        {
            "page": "contacts",
            "view": "active" if query else view,
            "q": query,
            "contacts": items,
            "orgs": _orgs(request),
        },
    )


@router.get("/suggest", response_class=HTMLResponse)
def suggest(request: Request, q: str = "", contact: str = "") -> HTMLResponse:
    """자동완성 — `<datalist>` 안에 넣을 `<option>` 조각.

    검색어는 `q`, 또는 입력란 이름 그대로 `contact` (멤버 추가 폼이 그대로 보낸다).
    """
    items = services(request).contacts().search(q or contact)
    return render(request, "contacts/_suggest.html", {"contacts": items, "orgs": _orgs(request)})


@router.get("/new", response_class=HTMLResponse)
def new_form(request: Request) -> HTMLResponse:
    return render(request, "contacts/form.html", _form_context(request, ContactDraft()))


@router.post("", response_class=HTMLResponse)
def create(request: Request, form: FormData) -> Response:
    draft = _draft(form)
    try:
        contact = services(request).contacts().create(draft)
    except InvalidInputError as exc:
        return render(request, "contacts/_form.html", _form_context(request, draft, exc.errors))
    return hx_redirect(f"/contacts/{contact.id}")


@router.get("/{contact_id}", response_class=HTMLResponse)
def detail(request: Request, contact_id: str) -> HTMLResponse:
    svc = services(request)
    contact = svc.contacts().get(contact_id)
    orgs = _orgs(request)
    return render(
        request,
        "contacts/detail.html",
        {
            "page": "contacts",
            "contact": contact,
            "org": orgs.get(contact.org_id) if contact.org_id else None,
            "org_names": {i: o.name for i, o in orgs.items()},
            "memberships": _memberships(request, contact.id),
            "history": svc.audit().history(Contact.AUDIT_ENTITY, contact.id),
        },
    )


@router.get("/{contact_id}/edit", response_class=HTMLResponse)
def edit_form(request: Request, contact_id: str) -> HTMLResponse:
    contact = services(request).contacts().get(contact_id)
    context = _form_context(request, ContactDraft.of(contact), contact=contact)
    return render(request, "contacts/form.html", context)


@router.post("/{contact_id}", response_class=HTMLResponse)
def update(request: Request, contact_id: str, form: FormData) -> Response:
    svc = services(request).contacts()
    contact = svc.get(contact_id)
    draft = _draft(form)
    try:
        svc.update(contact_id, draft)
    except InvalidInputError as exc:
        context = _form_context(request, draft, exc.errors, contact=contact)
        return render(request, "contacts/_form.html", context)
    return hx_redirect(f"/contacts/{contact_id}")


@router.post("/{contact_id}/archive", response_class=HTMLResponse)
def archive(request: Request, contact_id: str) -> Response:
    try:
        services(request).contacts().archive(contact_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/contacts/{contact_id}")


@router.post("/{contact_id}/restore", response_class=HTMLResponse)
def restore(request: Request, contact_id: str) -> Response:
    try:
        services(request).contacts().restore(contact_id)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect(f"/contacts/{contact_id}")


@router.get("/{contact_id}/delete", response_class=HTMLResponse)
def delete_confirm(request: Request, contact_id: str) -> HTMLResponse:
    contact = services(request).contacts().get(contact_id)
    return render(request, "delete.html", _delete_context(contact))


@router.post("/{contact_id}/delete", response_class=HTMLResponse)
def delete(request: Request, contact_id: str, form: FormData) -> Response:
    svc = services(request).contacts()
    contact = svc.get(contact_id)
    try:
        svc.delete(contact_id, confirm=form.get("confirm", ""))
    except InvalidInputError as exc:
        context = _delete_context(contact) | {"error": exc.errors.get("confirm", str(exc))}
        return render(request, "_confirm_delete.html", context)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return hx_redirect("/contacts?view=archived")


# ---------------------------------------------------------------- 도우미


def _draft(form: dict[str, str]) -> ContactDraft:
    return ContactDraft(
        name=form.get("name", ""),
        emails=form.get("emails", ""),
        org_id=form.get("org_id", ""),
        title=form.get("title", ""),
        phone=form.get("phone", ""),
        note=form.get("note", ""),
    )


def _memberships(request: Request, contact_id: str) -> list[dict[str, Any]]:
    """참여 프로젝트: [{project, role}] (보관된 프로젝트 포함)."""
    svc = services(request)
    projects = {p.id: p for p in svc.projects().find(archived=None)}
    return [
        {"project": projects[m.project_id], "role": m.role}
        for m in svc.members().of_contact(contact_id)
        if m.project_id in projects
    ]


def _orgs(request: Request) -> dict[str, Organization]:
    return {o.id: o for o in services(request).organizations().find(archived=None)}


def _form_context(
    request: Request,
    draft: ContactDraft,
    errors: dict[str, str] | None = None,
    *,
    contact: Contact | None = None,
) -> dict[str, Any]:
    orgs = [o for o in _orgs(request).values() if not o.archived or o.id == draft.org_id]
    return {
        "page": "contacts",
        "draft": draft,
        "errors": errors or {},
        "contact": contact,
        "action": f"/contacts/{contact.id}" if contact else "/contacts",
        "orgs": orgs,
    }


def _delete_context(contact: Contact) -> dict[str, Any]:
    return {
        "page": "contacts",
        "title": f"담당자 삭제 — {contact.name}",
        "subject": contact.name,
        "expected_label": "담당자 이름",
        "expected": contact.name,
        "action": f"/contacts/{contact.id}/delete",
        "cancel_url": f"/contacts/{contact.id}",
        "archived": contact.archived,
        "error": None,
    }
