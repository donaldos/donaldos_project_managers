"""메일 규칙 분류 (2-4, ADR 0010) — 프로젝트 규칙을 모아 스레드 단위로 분류하고 결과를 저장한다.

- 규칙 = 특성 프로필(1-6) + 자동 도메인(고객사·멤버 소속) + 멤버 주소. 보관된 프로젝트는 뺀다.
- 다시 분류할 스레드는 저장소가 고른다: 처음 · 규칙 지문이 바뀜 · 메일 수가 바뀜.
- 묶음(스레드 N개) 하나 = 트랜잭션 하나.
- 사람의 지정(2-7: 프로젝트 지정·업무 아님)은 따로 저장하고 분류할 때마다 가장 먼저 반영한다.
  지정하거나 풀면 그 스레드를 같은 트랜잭션에서 바로 다시 분류한다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime

from dpm.core.errors import NotFoundError
from dpm.domain.classification import (
    ProjectRules,
    RuleSet,
    ThreadAssignment,
    ThreadClassification,
    Verdict,
    Weights,
    classify_thread,
)
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.projects import Project
from dpm.domain.traits import TraitKind
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory
from dpm.services.traits import project_auto_domains

log = logging.getLogger(__name__)

BATCH_SIZE = 200
MAX_BATCHES = 100  # 한 번에 최대 2만 스레드 — 나머지는 다음 실행에서


@dataclass(slots=True)
class ClassifyReport:
    threads: int = 0
    assigned: int = 0  # 프로젝트가 정해진 스레드
    ambiguous: int = 0  # 저신뢰
    unclassified: int = 0  # 업무인데 프로젝트 없음 (저신뢰 포함)
    more: bool = False

    def summary(self) -> str:
        if not self.threads:
            return "분류: 바뀐 스레드 없음"
        text = (
            f"분류: 스레드 {self.threads} · 프로젝트 {self.assigned}"
            f" · 미분류 {self.unclassified} (저신뢰 {self.ambiguous})"
        )
        return text + (" · 남은 스레드는 다음 실행에서" if self.more else "")


class MailClassifyService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        weights: Weights,
        *,
        my_addresses: Callable[[], Collection[str]],
        batch_size: int = BATCH_SIZE,
        max_batches: int = MAX_BATCHES,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._weights = weights
        self._my_addresses = my_addresses
        self._batch_size = batch_size
        self._max_batches = max_batches

    def rules(self) -> RuleSet:
        mine = frozenset(a.lower() for a in self._my_addresses())
        with self._uow_factory() as uow:
            projects = tuple(
                _project_rules(uow, p, mine) for p in uow.projects.find(archived=False)
            )
            work = frozenset(
                d.lower() for org in uow.organizations.find(archived=False) for d in org.domains
            )
        return RuleSet(projects, self._weights, mine, work)

    def run(self, *, everything: bool = False) -> ClassifyReport:
        """바뀐 스레드만 분류한다. everything=True 면 결과를 모두 지우고 처음부터."""
        rules = self.rules()
        fingerprint = rules.fingerprint()
        report = ClassifyReport()
        if everything:
            with self._uow_factory() as uow:
                uow.classifications.clear()
                uow.commit()
        for _ in range(self._max_batches):
            now = self._clock.now()
            with self._uow_factory() as uow:
                ids = uow.classifications.stale_threads(fingerprint, limit=self._batch_size)
                for thread_id in ids:
                    result = _classify_one(uow, thread_id, rules, fingerprint, now)
                    report.threads += 1
                    report.assigned += result.project_id is not None
                    report.unclassified += result.unclassified
                    report.ambiguous += result.verdict is Verdict.AMBIGUOUS
                uow.commit()
            if len(ids) < self._batch_size:
                break
        else:
            report.more = True
        log.info("메일 분류", extra={"threads": report.threads, "assigned": report.assigned})
        return report

    # ------------------------------------------------------------ 사람의 지정 (2-7)

    def assign(self, thread_id: str, project_id: str) -> ThreadClassification:
        """스레드를 이 프로젝트로 지정한다. 규칙보다 항상 우선한다."""
        if not project_id.strip():
            raise InvalidInputError({"project": "프로젝트를 고르세요"})
        return self._decide(thread_id, project_id.strip())

    def mark_not_work(self, thread_id: str) -> ThreadClassification:
        """'업무 아님' — 프로젝트 없이 미분류함에서 뺀다."""
        return self._decide(thread_id, None)

    def unassign(self, thread_id: str) -> ThreadClassification:
        """사람의 지정을 지우고 규칙 결과로 돌아간다."""
        rules = self.rules()
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_thread(uow, thread_id)
            uow.classifications.unassign(thread_id)
            result = _classify_one(uow, thread_id, rules, rules.fingerprint(), now)
            uow.commit()
        return result

    def _decide(self, thread_id: str, project_id: str | None) -> ThreadClassification:
        rules = self.rules()
        now = self._clock.now()
        with self._uow_factory() as uow:
            _require_thread(uow, thread_id)
            if project_id is not None:
                project = uow.projects.get(project_id)
                if project is None:
                    raise NotFoundError("프로젝트를 찾을 수 없습니다 (이미 삭제됐을 수 있습니다)")
                if project.archived:
                    raise InvalidStateError("보관된 프로젝트로는 지정할 수 없습니다")
            uow.classifications.assign(ThreadAssignment(thread_id, project_id, now))
            result = _classify_one(uow, thread_id, rules, rules.fingerprint(), now)
            uow.commit()
        log.info("메일 수동 지정", extra={"thread_id": thread_id, "project_id": project_id})
        return result


def _require_thread(uow: UnitOfWork, thread_id: str) -> None:
    try:
        uow.mails.get_thread(thread_id)
    except LookupError as exc:
        raise NotFoundError("메일 스레드를 찾을 수 없습니다") from exc


def _classify_one(
    uow: UnitOfWork, thread_id: str, rules: RuleSet, fingerprint: str, now: datetime
) -> ThreadClassification:
    """스레드 하나를 (사람의 지정을 반영해) 분류하고 저장한다."""
    thread = uow.mails.get_thread(thread_id)
    result, mails = classify_thread(
        thread_id,
        uow.mails.in_thread(thread_id),
        rules,
        assignment=uow.classifications.assignment(thread_id),
    )
    uow.classifications.save(
        result, mails, rules_hash=fingerprint, mail_count=thread.mail_count, at=now
    )
    return result


def _project_rules(uow: UnitOfWork, project: Project, mine: frozenset[str]) -> ProjectRules:
    traits = uow.traits.for_project(project.id)

    def values(kind: TraitKind) -> tuple[str, ...]:
        return tuple(t.value for t in traits if t.kind is kind)

    auto = [a.domain for a in project_auto_domains(uow, project)]
    domains = dict.fromkeys(d.lower() for d in (*values(TraitKind.DOMAIN), *auto))
    people: dict[str, None] = {}
    for member in uow.members.for_project(project.id):
        contact = uow.contacts.get(member.contact_id)
        if contact is not None:
            people.update((e.lower(), None) for e in contact.emails if e.lower() not in mine)
    return ProjectRules(
        project_id=project.id,
        subject_patterns=values(TraitKind.SUBJECT),
        keywords=values(TraitKind.KEYWORD),
        excludes=values(TraitKind.EXCLUDE),
        domains=tuple(domains),
        participants=tuple(people),
        folders=values(TraitKind.FOLDER),
    )
