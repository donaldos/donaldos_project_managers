"""SQLAlchemy Unit of Work."""

from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from dpm.adapters.db.classifications import SqlMailClassificationRepository
from dpm.adapters.db.contacts import SqlContactRepository
from dpm.adapters.db.digests import SqlAiUsageRepository, SqlMailDigestRepository
from dpm.adapters.db.handling import SqlMailHandlingRepository
from dpm.adapters.db.mails import SqlMailRepository
from dpm.adapters.db.members import SqlProjectMemberRepository
from dpm.adapters.db.profile import SqlProfileRepository
from dpm.adapters.db.repositories import (
    SqlAppMetaRepository,
    SqlAuditLogRepository,
    SqlJobRunRepository,
    SqlOrganizationRepository,
    SqlProjectRepository,
)
from dpm.adapters.db.todos import SqlSuggestionRepository, SqlTodoRepository
from dpm.adapters.db.traits import SqlProjectTraitRepository
from dpm.core.errors import DatabaseError


class SqlAlchemyUnitOfWork:
    """`with` 블록 하나 = 세션 하나 = 트랜잭션 하나. commit 없이 나가면 되돌린다."""

    meta: SqlAppMetaRepository
    job_runs: SqlJobRunRepository
    audit: SqlAuditLogRepository
    organizations: SqlOrganizationRepository
    projects: SqlProjectRepository
    contacts: SqlContactRepository
    members: SqlProjectMemberRepository
    traits: SqlProjectTraitRepository
    profile: SqlProfileRepository
    mails: SqlMailRepository
    classifications: SqlMailClassificationRepository
    handling: SqlMailHandlingRepository
    digests: SqlMailDigestRepository
    ai_usage: SqlAiUsageRepository
    todos: SqlTodoRepository
    suggestions: SqlSuggestionRepository

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None

    def __enter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("UnitOfWork 는 중첩해서 열 수 없습니다")
        session = self._session_factory()
        self._session = session
        self.meta = SqlAppMetaRepository(session)
        self.job_runs = SqlJobRunRepository(session)
        self.audit = SqlAuditLogRepository(session)
        self.organizations = SqlOrganizationRepository(session)
        self.projects = SqlProjectRepository(session)
        self.contacts = SqlContactRepository(session)
        self.members = SqlProjectMemberRepository(session)
        self.traits = SqlProjectTraitRepository(session)
        self.profile = SqlProfileRepository(session)
        self.mails = SqlMailRepository(session)
        self.classifications = SqlMailClassificationRepository(session)
        self.handling = SqlMailHandlingRepository(session)
        self.digests = SqlMailDigestRepository(session)
        self.ai_usage = SqlAiUsageRepository(session)
        self.todos = SqlTodoRepository(session)
        self.suggestions = SqlSuggestionRepository(session)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self._require_session()
        try:
            session.rollback()  # commit 했다면 되돌릴 것이 없다
        finally:
            session.close()
            self._session = None
        if isinstance(exc, SQLAlchemyError):
            raise DatabaseError(f"DB 작업 실패: {type(exc).__name__}") from exc

    def commit(self) -> None:
        try:
            self._require_session().commit()
        except SQLAlchemyError as exc:
            raise DatabaseError(f"DB 저장 실패: {type(exc).__name__}") from exc

    def rollback(self) -> None:
        self._require_session().rollback()

    def _require_session(self) -> Session:
        if self._session is None:
            raise RuntimeError("UnitOfWork 가 열려 있지 않습니다 (with 블록 안에서 사용)")
        return self._session


class SqlAlchemyUnitOfWorkFactory:
    """호출할 때마다 새 UnitOfWork 를 만든다 (`ports.uow.UnitOfWorkFactory`)."""

    def __init__(self, engine: Engine) -> None:
        self._session_factory = sessionmaker(engine, expire_on_commit=False)

    def __call__(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)
