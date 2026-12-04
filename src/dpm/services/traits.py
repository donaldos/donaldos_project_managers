"""프로젝트 특성 프로필 유스케이스 — 추가·제거, 변경 이력은 프로젝트 단위 한 건.

고객 도메인은 직접 넣은 것 말고도 '자동 도메인'을 함께 보여 준다:
프로젝트 고객사와 멤버 소속 조직(내부 조직 제외)의 메일 도메인. 자동 도메인은 저장하지 않고
그때그때 계산하므로 조직 도메인을 고치면 바로 따라간다.
"""

from __future__ import annotations

from dataclasses import dataclass

from dpm.core.errors import NotFoundError
from dpm.domain.audit import AuditAction
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.organizations import OrgKind
from dpm.domain.projects import Project
from dpm.domain.traits import (
    PER_KIND_MAX,
    ProjectTrait,
    ProjectTraits,
    TraitKind,
    parse_kind,
    parse_values,
)
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.audit import record_change

# 키워드와 제외어에 같은 값이 있으면 서로 상쇄되므로 막는다
_OPPOSITE = {TraitKind.KEYWORD: TraitKind.EXCLUDE, TraitKind.EXCLUDE: TraitKind.KEYWORD}


@dataclass(frozen=True, slots=True)
class AutoDomain:
    domain: str
    org_name: str


class ProjectTraitService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    # ------------------------------------------------------------ 조회

    def of_project(self, project_id: str) -> ProjectTraits:
        with self._uow_factory() as uow:
            return _load(uow, project_id)

    def auto_domains(self, project_id: str) -> list[AutoDomain]:
        """고객사 + 멤버 소속 조직(내부 제외)의 도메인. 직접 넣은 도메인과 겹치면 뺀다."""
        with self._uow_factory() as uow:
            project = _require_project(uow, project_id)
            manual = set(_load(uow, project_id).values(TraitKind.DOMAIN))
            return [a for a in project_auto_domains(uow, project) if a.domain not in manual]

    # ------------------------------------------------------------ 변경

    def add(self, project_id: str, kind: str, raw: str) -> ProjectTraits:
        """값 여러 개를 한 번에 넣을 수 있다 (도메인·키워드·제외어는 쉼표, 모두 줄바꿈).

        이미 있는 값은 건너뛴다. 모두 이미 있으면 InvalidInputError.
        """
        trait_kind = parse_kind(kind)
        values = parse_values(trait_kind, raw)
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_editable_project(uow, project_id)
            before = _load(uow, project_id)
            new = [v for v in values if not before.has(trait_kind, v)]
            if not new:
                raise InvalidInputError({"value": f"이미 등록되어 있습니다: {', '.join(values)}"})
            _check_opposite(before, trait_kind, new)
            if len(before.values(trait_kind)) + len(new) > PER_KIND_MAX:
                raise InvalidInputError(
                    {"value": f"{trait_kind.label}은(는) {PER_KIND_MAX}개까지 등록할 수 있습니다"}
                )
            added = tuple(
                ProjectTrait(project_id=project_id, kind=trait_kind, value=v, added_at=now)
                for v in new
            )
            for trait in added:
                uow.traits.add(trait)
            after = ProjectTraits(project_id=project_id, items=before.items + added)
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after

    def remove(self, project_id: str, kind: str, value: str) -> ProjectTraits:
        trait_kind = parse_kind(kind)
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_editable_project(uow, project_id)
            before = _load(uow, project_id)
            if not before.has(trait_kind, value):
                raise NotFoundError(f"등록되지 않은 {trait_kind.label}입니다: {value}")
            uow.traits.delete(project_id, trait_kind, value)
            after = ProjectTraits(
                project_id=project_id,
                items=tuple(
                    t
                    for t in before.items
                    if not (t.kind is trait_kind and t.value.lower() == value.lower())
                ),
            )
            record_change(uow.audit, AuditAction.UPDATED, before=before, after=after, at=now)
            uow.commit()
        return after


def project_auto_domains(uow: UnitOfWork, project: Project) -> list[AutoDomain]:
    """고객사 + 멤버 소속 조직(내부 제외)의 도메인 (중복 없이, 고객사부터)."""
    org_ids = [project.org_id] if project.org_id else []
    for member in uow.members.for_project(project.id):
        contact = uow.contacts.get(member.contact_id)
        if contact is not None and contact.org_id:
            org_ids.append(contact.org_id)
    result: list[AutoDomain] = []
    for org_id in dict.fromkeys(org_ids):
        org = uow.organizations.get(org_id)
        if org is None or org.kind is OrgKind.INTERNAL:
            continue
        for domain in org.domains:
            if all(a.domain != domain for a in result):
                result.append(AutoDomain(domain, org.name))
    return result


def _load(uow: UnitOfWork, project_id: str) -> ProjectTraits:
    return ProjectTraits(project_id=project_id, items=tuple(uow.traits.for_project(project_id)))


def _require_project(uow: UnitOfWork, project_id: str) -> Project:
    project = uow.projects.get(project_id)
    if project is None:
        raise NotFoundError("프로젝트를 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
    return project


def _require_editable_project(uow: UnitOfWork, project_id: str) -> Project:
    project = _require_project(uow, project_id)
    if project.archived:
        raise InvalidStateError("보관된 프로젝트의 특성은 바꿀 수 없습니다. 먼저 복원하세요.")
    return project


def _check_opposite(traits: ProjectTraits, kind: TraitKind, values: list[str]) -> None:
    opposite = _OPPOSITE.get(kind)
    if opposite is None:
        return
    clash = [v for v in values if traits.has(opposite, v)]
    if clash:
        raise InvalidInputError(
            {"value": f"{opposite.label}에 이미 있는 값입니다: {', '.join(clash)}"}
        )
