"""내보내기 파일 형식 — JSON(전체, 복원용)과 CSV(담당자·프로젝트, 엑셀용). 표준 라이브러리만 쓴다.

이 앱이 만든 형식만 읽는다: JSON 은 `format`·`version` 표시, CSV 는 내보낸 그대로의 머리글 줄.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, NoReturn

from dpm.domain.contacts import Contact, ContactDraft
from dpm.domain.errors import InvalidInputError
from dpm.domain.members import ProjectMember
from dpm.domain.organizations import Organization, OrganizationDraft
from dpm.domain.profile import Profile, ProfileDraft
from dpm.domain.projects import Priority, Project, ProjectDraft, ProjectStatus
from dpm.domain.traits import ProjectTrait
from dpm.domain.transfer import (
    FORMAT,
    FORMAT_VERSION,
    MAX_RECORDS,
    MAX_TEXT_CHARS,
    Bundle,
    ContactRecord,
    MemberRecord,
    OrgRecord,
    ProjectRecord,
)

BOM = "﻿"  # 엑셀이 UTF-8 로 열도록
ARCHIVED_MARK = "Y"
CONTACT_COLUMNS = ("이름", "이메일", "소속", "직책", "전화", "메모", "보관")
PROJECT_COLUMNS = (
    "코드", "이름", "고객사", "유형", "상태", "중요도",
    "시작일", "종료일", "설명", "보관", "Notion",
)  # fmt: skip
# Notion 칸이 생기기 전(2026-12-04)에 내보낸 프로젝트 CSV 도 읽는다
PROJECT_COLUMNS_V1 = PROJECT_COLUMNS[:-1]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """내보낼 데이터 전체 (보관된 항목 포함)."""

    organizations: Sequence[Organization]
    contacts: Sequence[Contact]
    projects: Sequence[Project]  # 화면 정렬 순서
    members: Mapping[str, Sequence[ProjectMember]]  # 프로젝트 id → 멤버
    traits: Mapping[str, Sequence[ProjectTrait]]  # 프로젝트 id → 특성
    profile: Profile | None  # 저장한 적 있을 때만


# ================================================================== 쓰기


def dump_json(snapshot: Snapshot, *, exported_at: datetime, app_version: str) -> str:
    data = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "exported_at": exported_at.isoformat(),
        "app_version": app_version,
        "profile": _profile_json(snapshot.profile),
        "organizations": [_org_json(o) for o in snapshot.organizations],
        "contacts": [_contact_json(c) for c in snapshot.contacts],
        "projects": [
            _project_json(p, snapshot.members.get(p.id, ()), snapshot.traits.get(p.id, ()))
            for p in snapshot.projects
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _profile_json(profile: Profile | None) -> dict[str, Any] | None:
    if profile is None or not profile.saved:
        return None
    return {"name": profile.name, "emails": list(profile.emails), "signature": profile.signature}


def _org_json(o: Organization) -> dict[str, Any]:
    return {
        "id": o.id,
        "name": o.name,
        "kind": o.kind.value,
        "domains": list(o.domains),
        "note": o.note,
        "archived": o.archived,
    }


def _contact_json(c: Contact) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "emails": list(c.emails),
        "org_id": c.org_id,
        "title": c.title,
        "phone": c.phone,
        "note": c.note,
        "archived": c.archived,
    }


def _project_json(
    p: Project, members: Iterable[ProjectMember], traits: Iterable[ProjectTrait]
) -> dict[str, Any]:
    trait_map: dict[str, list[str]] = {}
    for t in traits:
        trait_map.setdefault(t.kind.value, []).append(t.value)
    return {
        "id": p.id,
        "code": p.code,
        "name": p.name,
        "org_id": p.org_id,
        "type": p.type,
        "status": p.status.value,
        "priority": p.priority.value,
        "start_date": _iso(p.start_date),
        "end_date": _iso(p.end_date),
        "description": p.description,
        "notion_url": p.notion_url,
        "archived": p.archived,
        "members": [{"contact_id": m.contact_id, "role": m.role.value} for m in members],
        "traits": trait_map,
    }


def dump_contacts_csv(contacts: Iterable[Contact], org_names: Mapping[str, str]) -> str:
    rows = [
        (
            c.name,
            "; ".join(c.emails),
            org_names.get(c.org_id, "") if c.org_id else "",
            c.title,
            c.phone,
            c.note,
            ARCHIVED_MARK if c.archived else "",
        )
        for c in contacts
    ]
    return _csv(CONTACT_COLUMNS, rows)


def dump_projects_csv(projects: Iterable[Project], org_names: Mapping[str, str]) -> str:
    rows = [
        (
            p.code,
            p.name,
            org_names.get(p.org_id, "") if p.org_id else "",
            p.type,
            p.status.label,
            p.priority.label,
            _iso(p.start_date) or "",
            _iso(p.end_date) or "",
            p.description,
            ARCHIVED_MARK if p.archived else "",
            p.notion_url,
        )
        for p in projects
    ]
    return _csv(PROJECT_COLUMNS, rows)


def _csv(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return BOM + buf.getvalue()


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


# ================================================================== 읽기


def load(text: str) -> Bundle:
    """파일 내용 → Bundle. 형식을 알아보고(JSON / 담당자 CSV / 프로젝트 CSV) 구조를 검사한다.

    값 자체의 검증(이메일 형식 등)은 가져올 때 Draft 가 한다.
    """
    if len(text) > MAX_TEXT_CHARS:
        _bad(f"파일이 너무 큽니다 (최대 {MAX_TEXT_CHARS:,}자)")
    body = text.removeprefix(BOM).strip()
    if not body:
        _bad("내용이 비어 있습니다")
    bundle = _load_json(body) if body.startswith("{") else _load_csv(body)
    if bundle.size > MAX_RECORDS:
        _bad(f"항목이 너무 많습니다 (최대 {MAX_RECORDS:,}개)")
    return bundle


def _bad(message: str) -> NoReturn:
    raise InvalidInputError({"file": message})


# ------------------------------------------------------------------ JSON


def _load_json(body: str) -> Bundle:
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        _bad(f"JSON 형식 오류 ({exc.lineno}행 {exc.colno}열): {exc.msg}")
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        _bad("DPM 에서 내보낸 파일이 아닙니다")
    version = data.get("version")
    if not isinstance(version, int) or version > FORMAT_VERSION:
        _bad(f"이 버전이 읽을 수 없는 파일 형식입니다 (version={version}). 앱을 업데이트하세요")
    return Bundle(
        source="json",
        organizations=tuple(_items(data, "organizations", _org_record)),
        contacts=tuple(_items(data, "contacts", _contact_record)),
        projects=tuple(_items(data, "projects", _project_record)),
        profile=_profile_draft(data.get("profile")),
    )


def _items[T](data: Mapping[str, Any], key: str, parse: Callable[[Reader], T]) -> list[T]:
    raw = data.get(key, [])
    if not isinstance(raw, list):
        _bad(f"'{key}' 는 목록이어야 합니다")
    result = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            _bad(f"'{key}' {i}번째 항목이 객체가 아닙니다")
        result.append(parse(Reader(item, f"{key} {i}번째")))
    return result


class Reader:
    """JSON 객체에서 타입을 확인하며 값 꺼내기. 틀리면 위치를 알려 주는 오류."""

    def __init__(self, data: Mapping[str, Any], where: str) -> None:
        self._d = data
        self._where = where

    def text(self, key: str) -> str:
        value = self._d.get(key)
        if value is None:
            return ""
        if not isinstance(value, str):
            _bad(f"{self._where} '{key}' 는 문자열이어야 합니다")
        return value

    def optional_id(self, key: str) -> str | None:
        return self.text(key) or None

    def flag(self, key: str) -> bool:
        value = self._d.get(key, False)
        if not isinstance(value, bool):
            _bad(f"{self._where} '{key}' 는 true/false 여야 합니다")
        return value

    def texts(self, key: str) -> list[str]:
        value = self._d.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            _bad(f"{self._where} '{key}' 는 문자열 목록이어야 합니다")
        return list(value)

    def objects(self, key: str) -> list[Reader]:
        value = self._d.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            _bad(f"{self._where} '{key}' 는 객체 목록이어야 합니다")
        return [Reader(v, f"{self._where} {key}") for v in value]

    def mapping(self, key: str) -> dict[str, list[str]]:
        value = self._d.get(key, {})
        if not isinstance(value, dict):
            _bad(f"{self._where} '{key}' 는 객체여야 합니다")
        inner = Reader(value, f"{self._where} {key}")
        return {str(k): inner.texts(str(k)) for k in value}


def _org_record(r: Reader) -> OrgRecord:
    draft = OrganizationDraft(
        name=r.text("name"),
        kind=r.text("kind"),
        domains="\n".join(r.texts("domains")),
        note=r.text("note"),
    )
    return OrgRecord(id=r.optional_id("id"), draft=draft, archived=r.flag("archived"))


def _contact_record(r: Reader) -> ContactRecord:
    draft = ContactDraft(
        name=r.text("name"),
        emails="\n".join(r.texts("emails")),
        org_id=r.text("org_id"),
        title=r.text("title"),
        phone=r.text("phone"),
        note=r.text("note"),
    )
    return ContactRecord(id=r.optional_id("id"), draft=draft, archived=r.flag("archived"))


def _project_record(r: Reader) -> ProjectRecord:
    draft = ProjectDraft(
        code=r.text("code"),
        name=r.text("name"),
        org_id=r.text("org_id"),
        type=r.text("type"),
        status=r.text("status"),
        priority=r.text("priority"),
        start_date=r.text("start_date"),
        end_date=r.text("end_date"),
        description=r.text("description"),
        notion_url=r.text("notion_url"),
    )
    members = tuple(
        MemberRecord(contact_id=m.text("contact_id"), role=m.text("role"))
        for m in r.objects("members")
    )
    traits = tuple((kind, v) for kind, values in r.mapping("traits").items() for v in values)
    return ProjectRecord(
        id=r.optional_id("id"),
        draft=draft,
        archived=r.flag("archived"),
        members=members,
        traits=traits,
    )


def _profile_draft(raw: Any) -> ProfileDraft | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        _bad("'profile' 은 객체여야 합니다")
    r = Reader(raw, "profile")
    return ProfileDraft(
        name=r.text("name"), emails="\n".join(r.texts("emails")), signature=r.text("signature")
    )


# ------------------------------------------------------------------ CSV


def _load_csv(body: str) -> Bundle:
    rows = list(csv.reader(io.StringIO(body)))
    header = tuple(cell.strip() for cell in rows[0])
    # (파일의 행 번호, 칸들) — 빈 줄은 건너뛰되 오류 메시지의 행 번호는 파일 그대로
    data = [(i, row) for i, row in enumerate(rows[1:], start=2) if any(c.strip() for c in row)]
    if header == CONTACT_COLUMNS:
        return Bundle(source="contacts.csv", contacts=tuple(_contact_rows(data)))
    if header in (PROJECT_COLUMNS, PROJECT_COLUMNS_V1):
        rows_ = _project_rows(data, width=len(header))
        return Bundle(source="projects.csv", projects=tuple(rows_))
    _bad(
        "DPM 에서 내보낸 JSON 또는 CSV 가 아닙니다. CSV 첫 줄은 다음 중 하나여야 합니다: "
        f"{','.join(CONTACT_COLUMNS)} / {','.join(PROJECT_COLUMNS)}"
    )


def _cells(row: list[str], width: int, line: int) -> list[str]:
    if len(row) > width:
        _bad(f"{line}행: 칸이 {len(row)}개입니다 (최대 {width}개)")
    return [cell.strip() for cell in row] + [""] * (width - len(row))


def _contact_rows(rows: list[tuple[int, list[str]]]) -> list[ContactRecord]:
    result = []
    for i, row in rows:
        name, emails, org, title, phone, note, archived = _cells(row, len(CONTACT_COLUMNS), i)
        draft = ContactDraft(name=name, emails=emails, title=title, phone=phone, note=note)
        result.append(ContactRecord(draft=draft, org_name=org, archived=_archived(archived, i)))
    return result


def _project_rows(rows: list[tuple[int, list[str]]], *, width: int) -> list[ProjectRecord]:
    result = []
    for i, row in rows:
        cells = _cells(row, width, i) + [""] * (len(PROJECT_COLUMNS) - width)
        code, name, org, kind, status, priority, start, end, desc, archived, notion = cells
        draft = ProjectDraft(
            code=code,
            name=name,
            type=kind,
            status=_enum_value(ProjectStatus, status, ProjectStatus.ACTIVE),
            priority=_enum_value(Priority, priority, Priority.MEDIUM),
            start_date=start,
            end_date=end,
            description=desc,
            notion_url=notion,
        )
        result.append(ProjectRecord(draft=draft, org_name=org, archived=_archived(archived, i)))
    return result


def _enum_value(enum: type[ProjectStatus] | type[Priority], raw: str, default: Any) -> str:
    """CSV 는 화면 이름(진행·상)으로 내보낸다. 이름·값 모두 받고, 비면 기본값."""
    if not raw:
        return str(default.value)
    for member in enum:
        if raw in (member.label, member.value):
            return member.value
    return raw  # 틀린 값은 Draft 검증이 알려 준다


def _archived(raw: str, line: int) -> bool:
    if raw.upper() in ("", "N"):
        return False
    if raw.upper() == ARCHIVED_MARK:
        return True
    _bad(f"{line}행: '보관' 칸은 {ARCHIVED_MARK} 또는 빈칸이어야 합니다")
