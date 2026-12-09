"""라우터 공용 도우미 — 서비스·템플릿 꺼내기, 폼 읽기, HTMX 응답.

폼은 HTMX 가 `application/x-www-form-urlencoded` 로 보낸다. 표준 라이브러리로 직접 읽어
python-multipart 의존성을 들이지 않는다. 파일 가져오기는 브라우저가 파일을 글자로 읽어
폼 값으로 보낸다 (`static/transfer.js`, ADR 0007).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import parse_qsl

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

if TYPE_CHECKING:
    from fastapi.templating import Jinja2Templates

    from dpm.web.app import WebServices

MAX_FORM_BYTES = 64 * 1024
MAX_FILE_FORM_BYTES = 32 * 1024 * 1024
MAX_FORM_FIELDS = 100
FORM_CONTENT_TYPE = "application/x-www-form-urlencoded"


def services(request: Request) -> WebServices:
    svc: WebServices = request.app.state.services
    return svc


def templates(request: Request) -> Jinja2Templates:
    tpl: Jinja2Templates = request.app.state.templates
    return tpl


def render(
    request: Request, name: str, context: dict[str, Any] | None = None, *, status: int = 200
) -> HTMLResponse:
    return templates(request).TemplateResponse(request, name, context or {}, status_code=status)


async def _form_data(request: Request) -> dict[str, str]:
    return await _read_form(request, MAX_FORM_BYTES)


async def _file_form_data(request: Request) -> dict[str, str]:
    return await _read_form(request, MAX_FILE_FORM_BYTES)


async def _read_form(request: Request, max_bytes: int) -> dict[str, str]:
    """폼 본문 → {이름: 값}. 같은 이름이 여러 번 오면 마지막 값."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != FORM_CONTENT_TYPE:
        return {}
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(status_code=413, detail="입력 내용이 너무 깁니다")
    body = await request.body()
    if len(body) > max_bytes:
        raise HTTPException(status_code=413, detail="입력 내용이 너무 깁니다")
    try:
        pairs = parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=False,
            max_num_fields=MAX_FORM_FIELDS,
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="폼 내용을 읽을 수 없습니다") from exc
    return dict(pairs)


FormData = Annotated[dict[str, str], Depends(_form_data)]
# 파일 내용을 글자로 담아 보내는 폼 (가져오기). URL 인코딩으로 한글은 약 3배로 늘어난다
FileFormData = Annotated[dict[str, str], Depends(_file_form_data)]


def hx_redirect(url: str) -> Response:
    """HTMX 요청 성공 후 페이지 이동."""
    return Response(status_code=200, headers={"HX-Redirect": url})


def hx_refresh() -> Response:
    return Response(status_code=200, headers={"HX-Refresh": "true"})


def flash(
    request: Request, message: str, *, kind: str = "error", target: str = "#flash"
) -> HTMLResponse:
    """버튼 동작이 실패했을 때 — 알림 영역(기본: 페이지 위쪽 #flash)에 메시지를 띄운다.

    버튼이 화면 아래쪽에 있으면 target 으로 버튼 옆 자리를 준다 (위쪽 알림은 안 보일 수 있음)."""
    response = render(request, "_flash.html", {"message": message, "kind": kind})
    response.headers["HX-Retarget"] = target
    response.headers["HX-Reswap"] = "innerHTML"
    return response
