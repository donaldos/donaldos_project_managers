"""담당자(연락처) 유스케이스 — 등록·수정·보관·복원·완전 삭제, 검색, 메일 주소로 찾기.

자동 연결 규칙 (규칙 우선, 사람이 확정)
- 등록할 때 소속을 고르지 않았고, 이메일 도메인이 **조직 하나**에만 해당하면
  그 조직을 소속으로 정한다
- 사람이 고른 소속(또는 수정 화면에서 비운 소속)은 그대로 둔다 — 수정할 때는 자동 연결하지 않는다
"""

from __future__ import annotations

from dpm.core.errors import ConflictError, NotFoundError
from dpm.core.ids import IdFactory, new_id
from dpm.domain.audit import AuditAction
from dpm.domain.contacts import Contact, ContactDraft, ContactFields, email_domain, normalize_email
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import Organization
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change

SEARCH_LIMIT = 10


class ContactService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, *, ids: IdFactory = new_id
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._ids = ids

    # ------------------------------------------------------------ 조회

    def find(self, *, archived: bool | None = False, org_id: str | None = None) -> list[Contact]:
        with self._uow_factory() as uow:
            return uow.contacts.find(archived=archived, org_id=org_id)

    def get(self, contact_id: str) -> Contact:
        with self._uow_factory() as uow:
            return _require(uow, contact_id)

    def search(self, query: str, *, limit: int = SEARCH_LIMIT) -> list[Contact]:
        """자동완성용. 빈 검색어는 결과 없음."""
        if not query.strip():
            return []
        with self._uow_factory() as uow:
            return uow.contacts.search(query, limit=limit)

    def by_email(self, address: str) -> Contact | None:
        """메일 주소 → 등록된 담당자 (대소문자 무시). 형식이 틀리거나 없으면 None."""
        try:
            email = normalize_email(address)
        except ValueError:
            return None
        with self._uow_factory() as uow:
            return uow.contacts.get_by_email(email)

    def organization_for(self, address: str) -> Organization | None:
        """메일 주소의 도메인으로 등록된 조직 (보관된 조직 포함)."""
        try:
            domain = email_domain(normalize_email(address))
        except ValueError:
            return None
        with self._uow_factory() as uow:
            owner = uow.organizations.domain_owners([domain]).get(domain)
            return None if owner is None else uow.organizations.get(owner)

    # ------------------------------------------------------------ 변경

    def create(self, draft: ContactDraft) -> Contact:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            contact = Contact.create(id=self._ids(), fields=fields, now=now)
            _check_references(uow, fields, own_id=contact.id, current_org=None)
            if contact.org_id is None:
                contact = contact.edit(_with_org(fields, _org_by_domain(uow, fields)), now=now)
            uow.contacts.add(contact)
            record_change(uow.audit, AuditAction.CREATED, after=contact, at=now)
            uow.commit()
        return contact

    def update(self, contact_id: str, draft: ContactDraft) -> Contact:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, contact_id)
            _check_references(uow, fields, own_id=contact_id, current_org=before.org_id)
            after = before.edit(fields, now=now)
            if after.audit_fields() == before.audit_fields():
                return before
            uow.contacts.update(after)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def archive(self, contact_id: str) -> Contact:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, contact_id)
            after = before.archive(now=now)
            uow.contacts.update(after)
            record_change(uow.audit, AuditAction.ARCHIVED, before=before, after=after, at=now)
            uow.commit()
        return after

    def restore(self, contact_id: str) -> Contact:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, contact_id)
            after = before.restore(now=now)
            uow.contacts.update(after)
            record_change(uow.audit, AuditAction.RESTORED, before=before, after=after, at=now)
            uow.commit()
        return after

    def delete(self, contact_id: str, *, confirm: str) -> None:
        """보관된 담당자만, 이름을 정확히 입력했을 때만 완전히 삭제한다."""
        now = self._clock.now()
        with self._uow_factory() as uow:
            contact = _require(uow, contact_id)
            contact.check_deletable(confirm)
            joined = uow.members.for_contact(contact_id)
            if joined:
                raise ConflictError(
                    f"프로젝트 {len(joined)}개의 멤버라 삭제할 수 없습니다. "
                    "프로젝트 화면에서 먼저 멤버에서 빼세요."
                )
            uow.contacts.delete(contact_id)
            record_change(uow.audit, AuditAction.DELETED, before=contact, at=now)
            uow.commit()


def _require(uow: UnitOfWork, contact_id: str) -> Contact:
    contact = uow.contacts.get(contact_id)
    if contact is None:
        raise NotFoundError("담당자를 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
    return contact


def _check_references(
    uow: UnitOfWork, fields: ContactFields, *, own_id: str, current_org: str | None
) -> None:
    errors: dict[str, str] = {}
    taken = {e: c for e, c in uow.contacts.email_owners(fields.emails).items() if c != own_id}
    if taken:
        names = []
        for email, owner in taken.items():
            other = uow.contacts.get(owner)
            names.append(f"{email} ({other.name if other else '다른 담당자'})")
        errors["emails"] = f"다른 담당자가 쓰는 주소입니다: {', '.join(names)}"
    if fields.org_id is not None:
        org = uow.organizations.get(fields.org_id)
        if org is None:
            errors["org_id"] = "소속을 목록에서 고르세요"
        elif org.archived and fields.org_id != current_org:
            errors["org_id"] = f"보관된 조직은 고를 수 없습니다: {org.name}"
    if errors:
        raise InvalidInputError(errors)


def _org_by_domain(uow: UnitOfWork, fields: ContactFields) -> str | None:
    """이메일 도메인이 가리키는 사용 중 조직이 정확히 하나면 그 id."""
    domains = {email_domain(e) for e in fields.emails}
    owners = set(uow.organizations.domain_owners(domains).values())
    active = [o for o in owners if (org := uow.organizations.get(o)) and not org.archived]
    return active[0] if len(active) == 1 else None


def _with_org(fields: ContactFields, org_id: str | None) -> ContactFields:
    return ContactFields(
        name=fields.name,
        emails=fields.emails,
        org_id=org_id,
        title=fields.title,
        phone=fields.phone,
        note=fields.note,
    )
