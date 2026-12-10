"""Unit of Work 포트 — 서비스 메서드 1개 = UoW 1개 = 트랜잭션 1개.

사용법::

    with uow_factory() as uow:
        uow.job_runs.add(...)
        uow.commit()          # commit 하지 않고 블록을 나가면 모두 되돌린다
"""

from collections.abc import Callable
from types import TracebackType
from typing import Protocol, Self

from dpm.ports.mail_store import (
    AiUsageRepository,
    MailClassificationRepository,
    MailDigestRepository,
    MailHandlingRepository,
    MailRepository,
)
from dpm.ports.repositories import (
    AppMetaRepository,
    AuditLogRepository,
    ContactRepository,
    JobRunRepository,
    OrganizationRepository,
    ProfileRepository,
    ProjectMemberRepository,
    ProjectRepository,
    ProjectTraitRepository,
)
from dpm.ports.todos import SuggestionRepository, TodoRepository


class UnitOfWork(Protocol):
    @property
    def meta(self) -> AppMetaRepository: ...

    @property
    def job_runs(self) -> JobRunRepository: ...

    @property
    def audit(self) -> AuditLogRepository: ...

    @property
    def organizations(self) -> OrganizationRepository: ...

    @property
    def projects(self) -> ProjectRepository: ...

    @property
    def contacts(self) -> ContactRepository: ...

    @property
    def members(self) -> ProjectMemberRepository: ...

    @property
    def traits(self) -> ProjectTraitRepository: ...

    @property
    def profile(self) -> ProfileRepository: ...

    @property
    def mails(self) -> MailRepository: ...

    @property
    def classifications(self) -> MailClassificationRepository: ...

    @property
    def handling(self) -> MailHandlingRepository: ...

    @property
    def digests(self) -> MailDigestRepository: ...

    @property
    def ai_usage(self) -> AiUsageRepository: ...

    @property
    def todos(self) -> TodoRepository: ...

    @property
    def suggestions(self) -> SuggestionRepository: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


UnitOfWorkFactory = Callable[[], UnitOfWork]
