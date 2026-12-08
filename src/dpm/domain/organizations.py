"""조직(회사) — 메일 도메인으로 담당자·프로젝트를 자동 연결하는 기준."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError, InvalidStateError

NAME_MAX = 200
NOTE_MAX = 5000
DOMAIN_MAX = 253

# 라벨 하나: 영숫자로 시작·끝, 가운데 하이픈 허용, 63자 이하. 마지막 라벨(TLD)은 영문 2자 이상
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class OrgKind(StrEnum):
    INTERNAL = "internal"
    CUSTOMER = "customer"
    PARTNER = "partner"
    OTHER = "other"

    @property
    def label(self) -> str:
        return _KIND_LABELS[self]


_KIND_LABELS = {
    OrgKind.INTERNAL: "내부",
    OrgKind.CUSTOMER: "고객사",
    OrgKind.PARTNER: "협력사",
    OrgKind.OTHER: "기타",
}


def normalize_domain(raw: str) -> str:
    """' @Example.COM ' → 'example.com'. 메일 주소를 넣으면 @ 뒤만 쓴다.

    웹사이트 주소를 넣어도 메일 도메인으로 고친다:
    'https://www.example.com/about' → 'example.com' (메일 주소에는 www. 가 붙지 않는다).
    형식이 틀리면 ValueError.
    """
    value = raw.strip().lower()
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0].rsplit("@", 1)[-1].rstrip(".")
    if value.startswith("www.") and "." in value[4:]:
        value = value[4:]
    if len(value) > DOMAIN_MAX or not _DOMAIN_RE.fullmatch(value):
        raise ValueError(f"메일 도메인 형식이 아닙니다: {raw.strip()}")
    return value


@dataclass(frozen=True, slots=True)
class OrganizationFields:
    """검증·정규화가 끝난 조직 입력값."""

    name: str
    kind: OrgKind = OrgKind.CUSTOMER
    domains: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class OrganizationDraft:
    """사용자가 입력한 그대로의 값 (폼·가져오기). `validate()` 로 `OrganizationFields` 를 얻는다.

    domains 는 줄바꿈·쉼표·공백으로 구분한 문자열.
    """

    name: str = ""
    kind: str = OrgKind.CUSTOMER.value
    domains: str = ""
    note: str = ""

    @classmethod
    def of(cls, org: Organization) -> OrganizationDraft:
        """수정 폼의 초기값."""
        return cls(
            name=org.name, kind=org.kind.value, domains="\n".join(org.domains), note=org.note
        )

    def validate(self) -> OrganizationFields:
        errors: dict[str, str] = {}

        name = " ".join(self.name.split())
        if not name:
            errors["name"] = "이름을 입력하세요"
        elif len(name) > NAME_MAX:
            errors["name"] = f"이름은 {NAME_MAX}자 이하로 입력하세요"

        try:
            kind = OrgKind(self.kind.strip())
        except ValueError:
            errors["kind"] = "구분을 목록에서 고르세요"
            kind = OrgKind.CUSTOMER

        domains: list[str] = []
        bad: list[str] = []
        for token in re.split(r"[\s,;]+", self.domains):
            if not token:
                continue
            try:
                domain = normalize_domain(token)
            except ValueError:
                bad.append(token)
                continue
            if domain not in domains:
                domains.append(domain)
        if bad:
            errors["domains"] = f"메일 도메인 형식이 아닙니다: {', '.join(bad)}"

        note = self.note.strip()
        if len(note) > NOTE_MAX:
            errors["note"] = f"메모는 {NOTE_MAX}자 이하로 입력하세요"

        if errors:
            raise InvalidInputError(errors)
        return OrganizationFields(name=name, kind=kind, domains=tuple(domains), note=note)


@dataclass(frozen=True, slots=True, kw_only=True)
class Organization:
    AUDIT_ENTITY: ClassVar[str] = "organization"

    id: str
    name: str
    kind: OrgKind
    domains: tuple[str, ...] = ()
    note: str = ""
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, *, id: str, fields: OrganizationFields, now: datetime) -> Organization:
        return cls(
            id=id,
            name=fields.name,
            kind=fields.kind,
            domains=fields.domains,
            note=fields.note,
            created_at=now,
            updated_at=now,
        )

    @property
    def archived(self) -> bool:
        return self.archived_at is not None

    def edit(self, fields: OrganizationFields, *, now: datetime) -> Organization:
        return replace(
            self,
            name=fields.name,
            kind=fields.kind,
            domains=fields.domains,
            note=fields.note,
            updated_at=now,
        )

    def archive(self, *, now: datetime) -> Organization:
        if self.archived:
            raise InvalidStateError(f"이미 보관된 조직입니다: {self.name}")
        return replace(self, archived_at=now, updated_at=now)

    def restore(self, *, now: datetime) -> Organization:
        if not self.archived:
            raise InvalidStateError(f"보관된 조직이 아닙니다: {self.name}")
        return replace(self, archived_at=None, updated_at=now)

    def check_deletable(self, confirm: str) -> None:
        """완전 삭제 조건: 보관된 상태 + 확인 입력이 이름과 같음."""
        if not self.archived:
            raise InvalidStateError("보관한 조직만 완전히 삭제할 수 있습니다. 먼저 보관하세요.")
        if confirm.strip() != self.name:
            raise InvalidInputError({"confirm": "확인을 위해 조직 이름을 정확히 입력하세요"})

    def audit_fields(self) -> dict[str, JsonValue]:
        return {
            "name": self.name,
            "kind": self.kind.value,
            "domains": list(self.domains),
            "note": self.note,
            "archived_at": _iso(self.archived_at),
        }


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()
