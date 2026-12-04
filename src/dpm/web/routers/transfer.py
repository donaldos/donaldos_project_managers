"""데이터 화면 — 내보내기(파일 받기)와 가져오기(미리 보기 → 실행)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from dpm.core.errors import DpmError
from dpm.domain.errors import InvalidInputError
from dpm.services.transfer import ExportKind
from dpm.web.deps import FileFormData, render, services

router = APIRouter(prefix="/transfer")

_MEDIA_TYPES = {"json": "application/json", "contacts.csv": "text/csv", "projects.csv": "text/csv"}


@router.get("", response_class=HTMLResponse)
def page(request: Request) -> HTMLResponse:
    return render(request, "transfer/page.html", {"page": "transfer"})


def _download(request: Request, kind: ExportKind) -> Response:
    svc = services(request).transfer()
    return Response(
        content=svc.export(kind).encode("utf-8"),
        media_type=f"{_MEDIA_TYPES[kind]}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{svc.export_filename(kind)}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/export.json")
def export_json(request: Request) -> Response:
    return _download(request, "json")


@router.get("/contacts.csv")
def export_contacts(request: Request) -> Response:
    return _download(request, "contacts.csv")


@router.get("/projects.csv")
def export_projects(request: Request) -> Response:
    return _download(request, "projects.csv")


@router.post("/preview", response_class=HTMLResponse)
def preview(request: Request, form: FileFormData) -> HTMLResponse:
    return _result(request, form, apply=False)


@router.post("/import", response_class=HTMLResponse)
def import_(request: Request, form: FileFormData) -> HTMLResponse:
    return _result(request, form, apply=True)


def _result(request: Request, form: dict[str, str], *, apply: bool) -> HTMLResponse:
    content = form.get("content", "")
    context: dict[str, object] = {"filename": form.get("filename", ""), "content": content}
    svc = services(request).transfer()
    try:
        report = svc.apply(content) if apply else svc.preview(content)
    except InvalidInputError as exc:
        context["error"] = " / ".join(exc.errors.values())
    except DpmError as exc:
        context["error"] = str(exc)
    else:
        context["report"] = report
    return render(request, "transfer/_result.html", context)
