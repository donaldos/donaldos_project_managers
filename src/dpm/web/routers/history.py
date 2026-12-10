"""전체 변경 이력 화면 (최근 순)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dpm.domain.audit import AuditAction, AuditEntry
from dpm.domain.todos import TodoFilter
from dpm.web.deps import render, services
from dpm.web.present import ENTITY_LABELS, HANDLING_ENTITY, TODO_ENTITY

router = APIRouter()

# 이름을 보여 줄 때 쓰는 필드 (엔티티별)
_TITLE_FIELDS = {"project": ("code", "name"), "organization": ("name",), "contact": ("name",)}


@router.get("/history", response_class=HTMLResponse)
def history(request: Request, entity: str = "") -> HTMLResponse:
    svc = services(request)
    selected = entity if entity in ENTITY_LABELS else None
    entries = svc.audit().recent(entity=selected)
    orgs = svc.organizations().find(archived=None)
    projects = svc.projects().find(archived=None)
    titles = {("organization", o.id): o.name for o in orgs}
    titles |= {("project", p.id): f"{p.code} · {p.name}" for p in projects}
    titles |= {("project_member", p.id): f"{p.code} · {p.name}" for p in projects}
    titles |= {("project_traits", p.id): f"{p.code} · {p.name}" for p in projects}
    contacts = svc.contacts().find(archived=None)
    titles[("profile", "me")] = "내 프로필"
    titles |= {("contact", c.id): c.name for c in contacts}
    titles |= {_key(e): "받은 메일" for e in entries if e.entity == HANDLING_ENTITY}
    if any(e.entity == TODO_ENTITY for e in entries):
        todos = svc.todos().find(TodoFilter(status=None))
        titles |= {(TODO_ENTITY, v.todo.id): v.todo.title for v in todos}
    for e in entries:  # 삭제된 항목은 삭제 이력에 남은 값으로
        if e.action == AuditAction.DELETED:
            titles.setdefault(_key(e), _title_from_diff(e))
    return render(
        request,
        "history.html",
        {
            "page": "history",
            "entries": entries,
            "entity": selected,
            "entities": ENTITY_LABELS,
            "titles": {_key(e): titles.get(_key(e), "(삭제됨)") for e in entries},
            "org_names": {o.id: o.name for o in orgs}
            | {c.id: c.name for c in contacts}
            | {p.id: f"{p.code} · {p.name}" for p in projects},
        },
    )


def _key(entry: AuditEntry) -> tuple[str, str]:
    return (entry.entity, entry.entity_id)


def _title_from_diff(entry: AuditEntry) -> str:
    """삭제 이력에 남은 마지막 값으로 이름을 만든다."""
    parts = [
        str(entry.diff[f][0])
        for f in _TITLE_FIELDS.get(entry.entity, ())
        if f in entry.diff and entry.diff[f][0]
    ]
    return " · ".join(parts) + " (삭제됨)" if parts else "(삭제됨)"
