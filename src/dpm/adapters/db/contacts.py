"""담당자 Sql 리포지토리 — ORM 행 ↔ domain `Contact` 변환."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from dpm.adapters.db.models import ContactEmailRow, ContactRow
from dpm.adapters.db.repositories import archived_filter
from dpm.domain.contacts import Contact

_LIKE_ESCAPE = "\\"


def _like_pattern(query: str) -> str:
    escaped = (
        query.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


class SqlContactRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def add(self, contact: Contact) -> None:
        row = ContactRow(id=contact.id, created_at=contact.created_at)
        _fill(row, contact)
        self._s.add(row)
        self._s.flush()

    def update(self, contact: Contact) -> None:
        row = self._s.get(ContactRow, contact.id)
        if row is None:
            raise LookupError(f"담당자가 없습니다: id={contact.id}")
        _fill(row, contact)
        self._s.flush()

    def delete(self, contact_id: str) -> None:
        row = self._s.get(ContactRow, contact_id)
        if row is None:
            raise LookupError(f"담당자가 없습니다: id={contact_id}")
        self._s.delete(row)
        self._s.flush()

    def get(self, contact_id: str) -> Contact | None:
        row = self._s.get(ContactRow, contact_id)
        return None if row is None else _contact(row)

    def get_by_email(self, email: str) -> Contact | None:
        owner = self._s.get(ContactEmailRow, email.lower())
        return None if owner is None else self.get(owner.contact_id)

    def email_owners(self, emails: Iterable[str]) -> dict[str, str]:
        wanted = [e.lower() for e in emails]
        if not wanted:
            return {}
        stmt = select(ContactEmailRow).where(ContactEmailRow.email.in_(wanted))
        return {r.email: r.contact_id for r in self._s.scalars(stmt)}

    def find(self, *, archived: bool | None = False, org_id: str | None = None) -> list[Contact]:
        stmt = archived_filter(select(ContactRow), ContactRow, archived)
        if org_id is not None:
            stmt = stmt.where(ContactRow.org_id == org_id)
        stmt = stmt.order_by(ContactRow.name, ContactRow.id)
        return [_contact(r) for r in self._s.scalars(stmt)]

    def search(self, query: str, *, limit: int) -> list[Contact]:
        pattern = _like_pattern(query.strip().lower())
        by_email = select(ContactEmailRow.contact_id).where(
            ContactEmailRow.email.like(pattern, escape=_LIKE_ESCAPE)
        )
        stmt = (
            select(ContactRow)
            .where(ContactRow.archived_at.is_(None))
            .where(
                or_(
                    func.lower(ContactRow.name).like(pattern, escape=_LIKE_ESCAPE),
                    ContactRow.id.in_(by_email),
                )
            )
            .order_by(ContactRow.name, ContactRow.id)
            .limit(limit)
        )
        return [_contact(r) for r in self._s.scalars(stmt)]

    def count_by_org(self, org_id: str) -> int:
        stmt = select(func.count()).select_from(ContactRow).where(ContactRow.org_id == org_id)
        return self._s.scalar(stmt) or 0


def _fill(row: ContactRow, c: Contact) -> None:
    row.name = c.name
    row.org_id = c.org_id
    row.title = c.title
    row.phone = c.phone
    row.note = c.note
    row.archived_at = c.archived_at
    row.updated_at = c.updated_at
    # 차이만 반영 (같은 PK 를 지우고 다시 넣으면 INSERT 가 먼저 실행돼 충돌한다)
    existing = {e.email: e for e in row.emails}
    for gone in set(existing) - set(c.emails):
        row.emails.remove(existing[gone])
    for position, email in enumerate(c.emails):
        if email in existing:
            existing[email].position = position
        else:
            row.emails.append(ContactEmailRow(email=email, position=position))


def _contact(row: ContactRow) -> Contact:
    return Contact(
        id=row.id,
        name=row.name,
        emails=tuple(e.email for e in sorted(row.emails, key=lambda e: e.position)),
        org_id=row.org_id,
        title=row.title,
        phone=row.phone,
        note=row.note,
        archived_at=row.archived_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
