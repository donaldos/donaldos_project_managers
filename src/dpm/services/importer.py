"""가져오기 실행기 — Bundle 을 UoW 하나 안에서 순서대로 반영하고 결과를 모은다.

commit 은 하지 않는다. 호출하는 쪽(TransferService)이 미리 보기면 버리고, 실제 가져오기이고
오류가 없을 때만 commit 한다. 그래서 미리 보기와 실제 결과가 항상 같다.

같은 항목으로 보는 기준 (있으면 건너뜀)
- 조직: 같은 id → 같은 이름 → 도메인 하나라도 같은 조직
- 담당자: 같은 id → 이메일 하나라도 같은 담당자 → (이메일이 없으면) 같은 이름·같은 소속
- 프로젝트: 같은 id → 같은 코드. 이미 있는 프로젝트의 멤버·특성은 가져오지 않는다
- 내 프로필: 화면에서 저장한 적이 있으면 건너뜀
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from dpm.core.ids import IdFactory
from dpm.domain.audit import AuditAction
from dpm.domain.contacts import Contact
from dpm.domain.errors import InvalidInputError
from dpm.domain.members import ProjectMember, parse_role
from dpm.domain.organizations import Organization, OrganizationDraft, OrgKind
from dpm.domain.profile import Profile
from dpm.domain.projects import Project
from dpm.domain.traits import ProjectTrait, ProjectTraits, normalize_value, parse_kind
from dpm.domain.transfer import (
    Bundle,
    ContactRecord,
    ImportLine,
    ImportReport,
    OrgRecord,
    Outcome,
    ProjectRecord,
)
from dpm.ports.uow import UnitOfWork
from dpm.services.audit import record_change

ORG, CONTACT, PROJECT, PROFILE = "조직", "담당자", "프로젝트", "내 프로필"


class Importer:
    def __init__(self, uow: UnitOfWork, *, now: datetime, ids: IdFactory) -> None:
        self._uow = uow
        self._now = now
        self._ids = ids
        self._org_ids: dict[str, str] = {}  # 파일 id → DB id
        self._contact_ids: dict[str, str] = {}
        self._sort = uow.projects.max_sort_order()
        self.report = ImportReport(source="")

    def run(self, bundle: Bundle) -> ImportReport:
        self.report.source = bundle.source
        for org in bundle.organizations:
            self._org(org)
        for contact in bundle.contacts:
            self._contact(contact)
        for project in bundle.projects:
            self._project(project)
        if bundle.profile is not None:
            self._profile(bundle)
        return self.report

    # ------------------------------------------------------------ 조직

    def _org(self, rec: OrgRecord) -> str | None:
        try:
            fields = rec.draft.validate()
        except InvalidInputError as exc:
            self._error(ORG, rec.draft.name, exc)
            return None
        orgs = self._uow.organizations
        found = orgs.get(rec.id) if rec.id else None
        found = found or orgs.get_by_name(fields.name)
        if found is None:
            owners = orgs.domain_owners(fields.domains)
            found = orgs.get(next(iter(owners.values()))) if owners else None
        if found:
            return self._existing(ORG, found.name, rec.id, found.id, self._org_ids)
        org = Organization.create(id=rec.id or self._ids(), fields=fields, now=self._now)
        if rec.archived:
            org = org.archive(now=self._now)
        orgs.add(org)
        record_change(self._uow.audit, AuditAction.CREATED, after=org, at=self._now)
        return self._created(ORG, org.name, rec.id, org.id, self._org_ids)

    def _org_ref(self, file_id: str, name: str, *, kind: OrgKind, owner: str) -> str | None:
        """소속 참조 → DB 조직 id. JSON 은 파일 id, CSV 는 이름 (없으면 새로 만든다)."""
        if file_id:
            if file_id in self._org_ids:
                return self._org_ids[file_id]
            if self._uow.organizations.get(file_id) is not None:
                return file_id
            raise InvalidInputError({"org_id": f"{owner}: 소속 조직을 파일에서 찾을 수 없습니다"})
        if not name:
            return None
        found = self._uow.organizations.get_by_name(" ".join(name.split()))
        if found is not None:
            return found.id
        org_id = self._org(OrgRecord(draft=OrganizationDraft(name=name, kind=kind.value)))
        if org_id is None:
            raise InvalidInputError({"org_id": f"{owner}: 조직을 만들 수 없습니다 ({name})"})
        return org_id

    # ------------------------------------------------------------ 담당자

    def _contact(self, rec: ContactRecord) -> None:
        label = rec.draft.name
        try:
            org_id = self._org_ref(
                rec.draft.org_id, rec.org_name, kind=OrgKind.OTHER, owner=f"담당자 '{label}'"
            )
            fields = replace(rec.draft, org_id=org_id or "").validate()
        except InvalidInputError as exc:
            self._error(CONTACT, label, exc)
            return
        found = self._find_contact(rec.id, fields.emails, fields.name, fields.org_id)
        if found:
            self._existing(CONTACT, found.name, rec.id, found.id, self._contact_ids)
            return
        contact = Contact.create(id=rec.id or self._ids(), fields=fields, now=self._now)
        if rec.archived:
            contact = contact.archive(now=self._now)
        self._uow.contacts.add(contact)
        record_change(self._uow.audit, AuditAction.CREATED, after=contact, at=self._now)
        self._created(CONTACT, contact.name, rec.id, contact.id, self._contact_ids)

    def _find_contact(
        self, file_id: str | None, emails: tuple[str, ...], name: str, org_id: str | None
    ) -> Contact | None:
        contacts = self._uow.contacts
        if file_id and (found := contacts.get(file_id)):
            return found
        if emails:
            owners = contacts.email_owners(emails)
            return contacts.get(next(iter(owners.values()))) if owners else None
        same = [
            c
            for c in contacts.find(archived=None, org_id=org_id)
            if not c.emails and c.name.lower() == name.lower() and c.org_id == org_id
        ]
        return same[0] if same else None

    # ------------------------------------------------------------ 프로젝트

    def _project(self, rec: ProjectRecord) -> None:
        label = rec.draft.code
        try:
            org_id = self._org_ref(
                rec.draft.org_id, rec.org_name, kind=OrgKind.CUSTOMER, owner=f"프로젝트 '{label}'"
            )
            fields = replace(rec.draft, org_id=org_id or "").validate()
        except InvalidInputError as exc:
            self._error(PROJECT, label, exc)
            return
        projects = self._uow.projects
        found = projects.get(rec.id) if rec.id else None
        found = found or projects.get_by_code(fields.code)
        if found:
            skipped = "멤버·특성은 가져오지 않음" if rec.members or rec.traits else ""
            self.report.lines.append(ImportLine(PROJECT, found.code, Outcome.EXISTING, skipped))
            return
        self._sort += 1
        project = Project.create(
            id=rec.id or self._ids(), fields=fields, sort_order=self._sort, now=self._now
        )
        if rec.archived:
            project = project.archive(now=self._now)
        projects.add(project)
        record_change(self._uow.audit, AuditAction.CREATED, after=project, at=self._now)
        try:
            self._members(project, rec)
            self._traits(project, rec)
        except InvalidInputError as exc:
            self._error(PROJECT, label, exc)
            return
        detail = (
            f"멤버 {len(rec.members)}명 · 특성 {len(rec.traits)}개"
            if rec.members or rec.traits
            else ""
        )
        self.report.lines.append(ImportLine(PROJECT, project.code, Outcome.CREATED, detail))

    def _members(self, project: Project, rec: ProjectRecord) -> None:
        for m in rec.members:
            contact_id = self._contact_ids.get(m.contact_id) or (
                m.contact_id if self._uow.contacts.get(m.contact_id) else None
            )
            if contact_id is None:
                raise InvalidInputError({"members": "멤버 담당자를 파일에서 찾을 수 없습니다"})
            role = parse_role(m.role)
            if role is None:
                raise InvalidInputError({"members": "멤버 역할이 비어 있습니다"})
            if self._uow.members.get(project.id, contact_id) is not None:
                continue  # 같은 담당자가 두 번 — 첫 역할 유지
            member = ProjectMember(
                project_id=project.id, contact_id=contact_id, role=role, added_at=self._now
            )
            self._uow.members.add(member)
            record_change(self._uow.audit, AuditAction.CREATED, after=member, at=self._now)

    def _traits(self, project: Project, rec: ProjectRecord) -> None:
        if not rec.traits:
            return
        before = ProjectTraits(project_id=project.id)
        items: list[ProjectTrait] = []
        for raw_kind, raw_value in rec.traits:
            kind = parse_kind(raw_kind)
            try:
                value = normalize_value(kind, raw_value)
            except ValueError as exc:
                raise InvalidInputError({"traits": f"{kind.label}: {exc}"}) from None
            if any(t.kind is kind and t.value.lower() == value.lower() for t in items):
                continue
            trait = ProjectTrait(project_id=project.id, kind=kind, value=value, added_at=self._now)
            self._uow.traits.add(trait)
            items.append(trait)
        after = ProjectTraits(project_id=project.id, items=tuple(items))
        record_change(
            self._uow.audit, AuditAction.UPDATED, before=before, after=after, at=self._now
        )

    # ------------------------------------------------------------ 내 프로필

    def _profile(self, bundle: Bundle) -> None:
        assert bundle.profile is not None
        current = self._uow.profile.get()
        if current is not None:
            self.report.lines.append(
                ImportLine(PROFILE, current.name, Outcome.EXISTING, "화면에서 저장한 프로필 유지")
            )
            return
        try:
            profile = bundle.profile.apply(Profile(), now=self._now)
        except InvalidInputError as exc:
            self._error(PROFILE, bundle.profile.name, exc)
            return
        self._uow.profile.save(profile)
        record_change(self._uow.audit, AuditAction.CREATED, after=profile, at=self._now)
        self.report.lines.append(ImportLine(PROFILE, profile.name, Outcome.CREATED))

    # ------------------------------------------------------------ 결과

    def _created(
        self, entity: str, name: str, file_id: str | None, db_id: str, ids: dict[str, str]
    ) -> str:
        if file_id:
            ids[file_id] = db_id
        self.report.lines.append(ImportLine(entity, name, Outcome.CREATED))
        return db_id

    def _existing(
        self, entity: str, name: str, file_id: str | None, db_id: str, ids: dict[str, str]
    ) -> str:
        if file_id:
            ids[file_id] = db_id
        self.report.lines.append(ImportLine(entity, name, Outcome.EXISTING))
        return db_id

    def _error(self, entity: str, name: str, exc: InvalidInputError) -> None:
        reasons = " / ".join(exc.errors.values()) or str(exc)
        self.report.errors.append(f"{entity} '{name or '(이름 없음)'}': {reasons}")
