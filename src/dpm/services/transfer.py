"""내보내기·가져오기 유스케이스 (ROADMAP 1-8, ADR 0007).

- 내보내기: JSON(조직·담당자·프로젝트·멤버·특성·내 프로필 전체, 보관 포함) / CSV(담당자, 프로젝트)
- 가져오기: `preview` 로 먼저 결과를 보고, `apply` 로 반영한다. 둘은 같은 코드로 돌고
  `apply` 만 commit 한다 (오류가 하나라도 있으면 commit 하지 않음)

변경 이력·작업 기록·시각(등록일 등)은 내보내지 않는다. DB 전체를 옮기려면 `dpm backup/restore`.
"""

from __future__ import annotations

from typing import Literal

from dpm.core.clock import file_stamp
from dpm.core.ids import IdFactory, new_id
from dpm.domain.transfer import ImportReport
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.importer import Importer
from dpm.services.transfer_format import (
    Snapshot,
    dump_contacts_csv,
    dump_json,
    dump_projects_csv,
    load,
)

ExportKind = Literal["json", "contacts.csv", "projects.csv"]
EXPORT_KINDS: tuple[ExportKind, ...] = ("json", "contacts.csv", "projects.csv")


class TransferService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        *,
        app_version: str,
        ids: IdFactory = new_id,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._app_version = app_version
        self._ids = ids

    # ------------------------------------------------------------ 내보내기

    def export(self, kind: ExportKind) -> str:
        with self._uow_factory() as uow:
            snapshot = _snapshot(uow)
        org_names = {o.id: o.name for o in snapshot.organizations}
        if kind == "contacts.csv":
            return dump_contacts_csv(snapshot.contacts, org_names)
        if kind == "projects.csv":
            return dump_projects_csv(snapshot.projects, org_names)
        return dump_json(snapshot, exported_at=self._clock.now(), app_version=self._app_version)

    def export_filename(self, kind: ExportKind) -> str:
        """예: dpm-export-20261204-0930.json, dpm-contacts-20261204-0930.csv (현지 시각)."""
        stamp = file_stamp(self._clock.now(), seconds=False)
        if kind == "json":
            return f"dpm-export-{stamp}.json"
        return f"dpm-{kind.removesuffix('.csv')}-{stamp}.csv"

    # ------------------------------------------------------------ 가져오기

    def preview(self, text: str) -> ImportReport:
        """저장하지 않고 가져오기 결과만 본다. 파일 형식이 틀리면 InvalidInputError."""
        return self._run(text, commit=False)

    def apply(self, text: str) -> ImportReport:
        """오류가 없을 때만 저장한다 (`report.applied`)."""
        return self._run(text, commit=True)

    def _run(self, text: str, *, commit: bool) -> ImportReport:
        bundle = load(text)
        with self._uow_factory() as uow:
            report = Importer(uow, now=self._clock.now(), ids=self._ids).run(bundle)
            if commit and report.ok:
                uow.commit()
                report.applied = True
        return report


def _snapshot(uow: UnitOfWork) -> Snapshot:
    projects = uow.projects.find(archived=None)
    projects.sort(key=lambda p: (p.sort_order, p.created_at, p.id))
    return Snapshot(
        organizations=uow.organizations.find(archived=None),
        contacts=uow.contacts.find(archived=None),
        projects=projects,
        members={p.id: uow.members.for_project(p.id) for p in projects},
        traits={p.id: uow.traits.for_project(p.id) for p in projects},
        profile=uow.profile.get(),
    )
