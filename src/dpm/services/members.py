"""프로젝트 멤버 유스케이스 — 추가·역할 변경·제외, 변경 이력은 프로젝트 단위로 기록.

담당자는 화면 자동완성 값(대표 이메일, 이메일이 없으면 이름) 또는 담당자 id 로 지정한다.
"""

from __future__ import annotations

from dpm.core.errors import NotFoundError
from dpm.domain.audit import AuditAction
from dpm.domain.contacts import Contact, normalize_email
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.members import ProjectMember, ProjectRole, default_role, parse_role
from dpm.domain.projects import Project
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change


class ProjectMemberService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    # ------------------------------------------------------------ 조회

    def of_project(self, project_id: str) -> list[ProjectMember]:
        """역할 순(PM → 내부 → 고객 → 협력사), 같은 역할은 추가한 순."""
        order = list(ProjectRole)
        with self._uow_factory() as uow:
            members = uow.members.for_project(project_id)
        return sorted(members, key=lambda m: order.index(m.role))

    def of_contact(self, contact_id: str) -> list[ProjectMember]:
        with self._uow_factory() as uow:
            return uow.members.for_contact(contact_id)

    # ------------------------------------------------------------ 변경

    def add(self, project_id: str, contact_ref: str, role: str = "") -> ProjectMember:
        """role 이 비면 담당자 소속 조직의 구분으로 정한다."""
        chosen = parse_role(role)
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_editable_project(uow, project_id)
            contact = _resolve_contact(uow, contact_ref)
            if uow.members.get(project_id, contact.id) is not None:
                raise InvalidInputError({"contact": f"이미 멤버입니다: {contact.name}"})
            member = ProjectMember(
                project_id=project_id,
                contact_id=contact.id,
                role=chosen or _role_for(uow, contact),
                added_at=now,
            )
            uow.members.add(member)
            record_change(uow.audit, AuditAction.CREATED, after=member, at=now)
            uow.commit()
        return member

    def change_role(self, project_id: str, contact_id: str, role: str) -> ProjectMember:
        new_role = parse_role(role)
        if new_role is None:
            raise InvalidInputError({"role": "역할을 고르세요"})
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_editable_project(uow, project_id)
            before = _require_member(uow, project_id, contact_id)
            if before.role is new_role:
                return before
            after = before.with_role(new_role)
            uow.members.update(after)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def remove(self, project_id: str, contact_id: str) -> None:
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_editable_project(uow, project_id)
            member = _require_member(uow, project_id, contact_id)
            uow.members.delete(project_id, contact_id)
            record_change(uow.audit, AuditAction.DELETED, before=member, at=now)
            uow.commit()


def _require_editable_project(uow: UnitOfWork, project_id: str) -> Project:
    project = uow.projects.get(project_id)
    if project is None:
        raise NotFoundError("프로젝트를 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
    if project.archived:
        raise InvalidStateError("보관된 프로젝트의 멤버는 바꿀 수 없습니다. 먼저 복원하세요.")
    return project


def _require_member(uow: UnitOfWork, project_id: str, contact_id: str) -> ProjectMember:
    member = uow.members.get(project_id, contact_id)
    if member is None:
        raise NotFoundError("이 프로젝트의 멤버가 아닙니다")
    return member


def _resolve_contact(uow: UnitOfWork, ref: str) -> Contact:
    """id → 이메일 → 이름(사용 중, 정확히 일치) 순으로 찾는다."""
    value = ref.strip()
    if not value:
        raise InvalidInputError({"contact": "담당자를 입력하세요"})
    contact = uow.contacts.get(value)
    if contact is None:
        try:
            contact = uow.contacts.get_by_email(normalize_email(value))
        except ValueError:
            contact = None
    if contact is None:
        same = [c for c in uow.contacts.find() if c.name.lower() == value.lower()]
        if len(same) > 1:
            raise InvalidInputError(
                {"contact": f"'{value}' 이름이 {len(same)}명입니다. 이메일로 고르세요"}
            )
        contact = same[0] if same else None
    if contact is None:
        raise InvalidInputError({"contact": f"등록된 담당자가 아닙니다: {value}"})
    if contact.archived:
        raise InvalidInputError({"contact": f"보관된 담당자는 추가할 수 없습니다: {contact.name}"})
    return contact


def _role_for(uow: UnitOfWork, contact: Contact) -> ProjectRole:
    org = uow.organizations.get(contact.org_id) if contact.org_id else None
    role = default_role(org.kind if org else None)
    if role is None:
        raise InvalidInputError(
            {"role": f"{contact.name} 님은 소속으로 역할을 정할 수 없습니다. 역할을 고르세요"}
        )
    return role
