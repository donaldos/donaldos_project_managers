"""내 프로필 화면 — 보기와 수정을 한 화면에서."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.domain.errors import InvalidInputError
from dpm.domain.profile import Profile, ProfileDraft
from dpm.web.deps import FormData, hx_redirect, render, services

router = APIRouter(prefix="/profile")


@router.get("", response_class=HTMLResponse)
def profile_page(request: Request) -> HTMLResponse:
    svc = services(request)
    profile = svc.profile().get()
    context = _context(profile, ProfileDraft.of(profile))
    context["history"] = svc.audit().history(Profile.AUDIT_ENTITY, Profile.ID)
    context["saved_flag"] = request.query_params.get("saved") == "1"
    return render(request, "profile.html", context)


@router.post("", response_class=HTMLResponse)
def save(request: Request, form: FormData) -> Response:
    svc = services(request).profile()
    draft = ProfileDraft(
        name=form.get("name", ""),
        emails=form.get("emails", ""),
        signature=form.get("signature", ""),
    )
    try:
        svc.save(draft)
    except InvalidInputError as exc:
        return render(request, "_profile_form.html", _context(svc.get(), draft, exc.errors))
    return hx_redirect("/profile?saved=1")


def _context(
    profile: Profile, draft: ProfileDraft, errors: dict[str, str] | None = None
) -> dict[str, Any]:
    return {"page": "profile", "profile": profile, "draft": draft, "errors": errors or {}}
