"""프로젝트 특성 — 프로젝트 상세 화면 안의 '특성' 영역(#traits)을 HTMX 로 바꿔 그린다.

값에 '/' 등이 들어갈 수 있어 제거 요청도 경로가 아니라 폼 값(kind, value)으로 받는다.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import DomainError, InvalidInputError
from dpm.domain.projects import Project
from dpm.domain.traits import TraitKind
from dpm.web.deps import FormData, flash, render, services

router = APIRouter(prefix="/projects/{project_id}/traits")


def traits_context(
    request: Request,
    project: Project,
    *,
    errors: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    """특성 영역을 그리는 데 필요한 값 (상세 화면과 HTMX 응답이 함께 쓴다)."""
    svc = services(request).traits()
    traits = svc.of_project(project.id)
    return {
        "project": project,
        "trait_rows": [(k, traits.values(k)) for k in TraitKind],
        "auto_domains": svc.auto_domains(project.id),
        "trait_kinds": list(TraitKind),
        "trait_errors": errors or {},
        "trait_form": form or {},
    }


def _section(
    request: Request,
    project_id: str,
    *,
    errors: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> HTMLResponse:
    project = services(request).projects().get(project_id)
    context = traits_context(request, project, errors=errors, form=form)
    return render(request, "projects/_traits.html", context)


@router.post("", response_class=HTMLResponse)
def add(request: Request, project_id: str, form: FormData) -> Response:
    try:
        services(request).traits().add(project_id, form.get("kind", ""), form.get("value", ""))
    except InvalidInputError as exc:
        return _section(request, project_id, errors=exc.errors, form=form)
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    # 같은 종류를 이어서 넣기 쉽게 종류 선택은 남겨 둔다
    return _section(request, project_id, form={"kind": form.get("kind", "")})


@router.post("/remove", response_class=HTMLResponse)
def remove(request: Request, project_id: str, form: FormData) -> Response:
    try:
        services(request).traits().remove(project_id, form.get("kind", ""), form.get("value", ""))
    except (DomainError, DpmError) as exc:
        return flash(request, str(exc))
    return _section(request, project_id)
