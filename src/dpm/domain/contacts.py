"""담당자(연락처).

- 이메일은 여러 개, 소문자로 저장하고 **한 주소는 한 담당자에게만** 속한다
  → 메일 주소로 담당자를 찾을 수 있다
- 소속(내부/고객사/협력사)은 연결된 조직의 구분(`OrgKind`)으로 정해진다
- 이름은 겹칠 수 있다 (동명이인). 구분은 이메일로 한다
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.organizations import normalize_domain

NAME_MAX = 100
TITLE_MAX = 100
PHONE_MAX = 50
NOTE_MAX = 5000
EMAIL_MAX = 254

_LOCAL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_PHONE_RE = re.compile(r"^[0-9+()\-. ]*$")


def normalize_email(raw: str) -> str:
    """' Hong@Example.COM ' → 'hong@example.com'. 형식이 틀리면 ValueError."""
    value = raw.strip().strip("<>").lower()
    local, at, domain = value.rpartition("@")
    if not at or not _LOCAL_RE.fullmatch(local) or len(value) > EMAIL_MAX:
        raise ValueError(f"이메일 형식이 아닙니다: {raw.strip()}")
    try:
        domain = normalize_domain(domain)
    except ValueError as exc:
        raise ValueError(f"이메일 형식이 아닙니다: {raw.strip()}") from exc
    return f"{local}@{domain}"


def email_domain(email: str) -> str:
    return email.rpartition("@")[2]


@dataclass(frozen=True, slots=True)
class ContactFields:
    """검증·정규화가 끝난 담당자 입력값. `org_id` 존재 여부와 이메일 중복은 서비스가 확인한다."""

    name: str
    emails: tuple[str, ...] = ()
    org_id: str | None = None
    title: str = ""
    phone: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class ContactDraft:
    """사용자가 입력한 그대로의 값. emails 는 줄바꿈·쉼표·세미콜론·공백으로 구분한 문자열."""

    name: str = ""
    emails: str = ""
    org_id: str = ""
    title: str = ""
    phone: str = ""
    note: str = ""

    @classmethod
    def of(cls, contact: Contact) -> ContactDraft:
        return cls(
            name=contact.name,
            emails="\n".join(contact.emails),
            org_id=contact.org_id or "",
            title=contact.title,
            phone=contact.phone,
            note=contact.note,
        )

    def validate(self) -> ContactFields:
        errors: dict[str, str] = {}

        name = " ".join(self.name.split())
        if not name:
            errors["name"] = "이름을 입력하세요"
        elif len(name) > NAME_MAX:
            errors["name"] = f"이름은 {NAME_MAX}자 이하로 입력하세요"

        emails: list[str] = []
        bad: list[str] = []
        for token in re.split(r"[\s,;]+", self.emails):
            if not token:
                continue
            try:
                email = normalize_email(token)
            except ValueError:
                bad.append(token)
                continue
            if email not in emails:
                emails.append(email)
        if bad:
            errors["emails"] = f"이메일 형식이 아닙니다: {', '.join(bad)}"

        title = " ".join(self.title.split())
        if len(title) > TITLE_MAX:
            errors["title"] = f"직책은 {TITLE_MAX}자 이하로 입력하세요"

        phone = " ".join(self.phone.split())
        if len(phone) > PHONE_MAX or not _PHONE_RE.fullmatch(phone):
            errors["phone"] = "전화번호는 숫자와 + ( ) - . 공백만 쓸 수 있습니다"

        note = self.note.strip()
        if len(note) > NOTE_MAX:
            errors["note"] = f"메모는 {NOTE_MAX}자 이하로 입력하세요"

        if errors:
            raise InvalidInputError(errors)
        return ContactFields(
            name=name,
            emails=tuple(emails),
            org_id=self.org_id.strip() or None,
            title=title,
            phone=phone,
            note=note,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Contact:
    AUDIT_ENTITY: ClassVar[str] = "contact"

    id: str
    name: str
    emails: tuple[str, ...] = ()
    org_id: str | None = None
    title: str = ""
    phone: str = ""
    note: str = ""
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, *, id: str, fields: ContactFields, now: datetime) -> Contact:
        return cls(id=id, name="", created_at=now, updated_at=now).edit(fields, now=now)

    @property
    def archived(self) -> bool:
        return self.archived_at is not None

    @property
    def primary_email(self) -> str | None:
        return self.emails[0] if self.emails else None

    def edit(self, fields: ContactFields, *, now: datetime) -> Contact:
        return replace(
            self,
            name=fields.name,
            emails=fields.emails,
            org_id=fields.org_id,
            title=fields.title,
            phone=fields.phone,
            note=fields.note,
            updated_at=now,
        )

    def archive(self, *, now: datetime) -> Contact:
        if self.archived:
            raise InvalidStateError(f"이미 보관된 담당자입니다: {self.name}")
        return replace(self, archived_at=now, updated_at=now)

    def restore(self, *, now: datetime) -> Contact:
        if not self.archived:
            raise InvalidStateError(f"보관된 담당자가 아닙니다: {self.name}")
        return replace(self, archived_at=None, updated_at=now)

    def check_deletable(self, confirm: str) -> None:
        """완전 삭제 조건: 보관된 상태 + 확인 입력이 이름과 같음."""
        if not self.archived:
            raise InvalidStateError("보관한 담당자만 완전히 삭제할 수 있습니다. 먼저 보관하세요.")
        if confirm.strip() != self.name:
            raise InvalidInputError({"confirm": "확인을 위해 담당자 이름을 정확히 입력하세요"})

    def audit_fields(self) -> dict[str, JsonValue]:
        return {
            "name": self.name,
            "emails": list(self.emails),
            "org_id": self.org_id,
            "title": self.title,
            "phone": self.phone,
            "note": self.note,
            "archived_at": None if self.archived_at is None else self.archived_at.isoformat(),
        }
