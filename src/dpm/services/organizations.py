"""조직(회사) 유스케이스 — 등록·수정·보관·복원·완전 삭제, 모든 변경은 audit_log 에 기록."""

from __future__ import annotations

from dpm.core.errors import ConflictError, NotFoundError
from dpm.core.ids import IdFactory, new_id
from dpm.domain.audit import AuditAction
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import Organization, OrganizationDraft, OrganizationFields
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change


class OrganizationService:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, *, ids: IdFactory = new_id
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._ids = ids

    # ------------------------------------------------------------ 조회

    def find(self, *, archived: bool | None = False) -> list[Organization]:
        with self._uow_factory() as uow:
            return uow.organizations.find(archived=archived)

    def get(self, org_id: str) -> Organization:
        with self._uow_factory() as uow:
            return _require(uow, org_id)

    # ------------------------------------------------------------ 변경

    def create(self, draft: OrganizationDraft) -> Organization:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            org = Organization.create(id=self._ids(), fields=fields, now=now)
            _check_unique(uow, fields, own_id=org.id)
            uow.organizations.add(org)
            record_change(uow.audit, AuditAction.CREATED, after=org, at=now)
            uow.commit()
        return org

    def update(self, org_id: str, draft: OrganizationDraft) -> Organization:
        fields = draft.validate()
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, org_id)
            _check_unique(uow, fields, own_id=org_id)
            after = before.edit(fields, now=now)
            if after.audit_fields() == before.audit_fields():
                return before  # 바뀐 것 없음 — 수정 시각도 그대로 둔다
            uow.organizations.update(after)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def archive(self, org_id: str) -> Organization:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, org_id)
            after = before.archive(now=now)
            uow.organizations.update(after)
            record_change(uow.audit, AuditAction.ARCHIVED, before=before, after=after, at=now)
            uow.commit()
        return after

    def restore(self, org_id: str) -> Organization:
        now = self._clock.now()
        with self._uow_factory() as uow:
            before = _require(uow, org_id)
            after = before.restore(now=now)
            uow.organizations.update(after)
            record_change(uow.audit, AuditAction.RESTORED, before=before, after=after, at=now)
            uow.commit()
        return after

    def delete(self, org_id: str, *, confirm: str) -> None:
        """보관된 조직만, 이름을 정확히 입력했을 때만 완전히 삭제한다."""
        now = self._clock.now()
        with self._uow_factory() as uow:
            org = _require(uow, org_id)
            org.check_deletable(confirm)
            projects = uow.projects.count_by_org(org_id)
            contacts = uow.contacts.count_by_org(org_id)
            if projects or contacts:
                used = [
                    f"프로젝트 {projects}개" if projects else "",
                    f"담당자 {contacts}명" if contacts else "",
                ]
                raise ConflictError(
                    f"이 조직에 연결된 {', '.join(u for u in used if u)}이(가) 있어 "
                    "삭제할 수 없습니다. 연결을 먼저 바꾸세요."
                )
            uow.organizations.delete(org_id)
            record_change(uow.audit, AuditAction.DELETED, before=org, at=now)
            uow.commit()


def _require(uow: UnitOfWork, org_id: str) -> Organization:
    org = uow.organizations.get(org_id)
    if org is None:
        raise NotFoundError("조직을 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
    return org


def _check_unique(uow: UnitOfWork, fields: OrganizationFields, *, own_id: str) -> None:
    errors: dict[str, str] = {}
    same_name = uow.organizations.get_by_name(fields.name)
    if same_name is not None and same_name.id != own_id:
        errors["name"] = f"같은 이름의 조직이 이미 있습니다: {same_name.name}"
    taken = {
        domain: owner
        for domain, owner in uow.organizations.domain_owners(fields.domains).items()
        if owner != own_id
    }
    if taken:
        names = []
        for domain, owner in taken.items():
            other = uow.organizations.get(owner)
            names.append(f"{domain} ({other.name if other else '다른 조직'})")
        errors["domains"] = f"다른 조직에 이미 등록된 도메인입니다: {', '.join(names)}"
    if errors:
        raise InvalidInputError(errors)
