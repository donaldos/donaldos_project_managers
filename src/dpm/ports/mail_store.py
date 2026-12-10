"""저장된 메일 리포지토리 포트 (2-2). `UnitOfWork.mails` 로 쓴다."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from dpm.domain.ai_usage import AiUsage
from dpm.domain.classification import (
    MailClassification,
    ThreadAssignment,
    ThreadClassification,
)
from dpm.domain.mail_digest import MailDigest
from dpm.domain.mail_handling import HandlingStatus, MailHandling
from dpm.domain.mail_query import MailFilter, ThreadSummary
from dpm.domain.mail_store import Mail, MailAccountState, MailThread


class MailRepository(Protocol):
    # ------------------------------------------------------------ 계정 수집 상태
    def account(self, name: str) -> MailAccountState | None: ...

    def save_account(self, state: MailAccountState) -> None:
        """없으면 추가, 있으면 덮어쓴다."""
        ...

    # ------------------------------------------------------------ 메일
    def has_message(self, message_id: str) -> bool: ...

    def add(self, mail: Mail) -> None: ...

    def get(self, mail_id: str) -> Mail: ...

    def in_thread(self, thread_id: str) -> list[Mail]:
        """스레드의 메일, 오래된 것부터."""
        ...

    def latest(self, limit: int = 50) -> list[Mail]:
        """최근 메일부터 (메일 날짜, 없으면 수집 시각)."""
        ...

    def count(self) -> int: ...

    def open_mails(
        self, *, limit: int, mail_id: str | None = None
    ) -> list[tuple[Mail, HandlingStatus]]:
        """처리함 (ADR 0016): 업무 스레드의 받은 메일 중 응답 대기·검토 중인 것과 그 상태.

        응답 대기 먼저, 그 안에서 최근 메일부터.
        mail_id 를 주면 그 메일만 (처리함에 없으면 빈 목록).
        """
        ...

    def count_open(self) -> int:
        """처리함에 있는 메일 수."""
        ...

    def find_threads(
        self, filter: MailFilter, *, since: datetime | None, limit: int
    ) -> tuple[list[ThreadSummary], bool]:
        """조건에 맞는 스레드(최근 것부터, 분류 결과 포함)와 더 있는지.

        since = 마지막 메일이 이 시각 이후.
        """
        ...

    # ------------------------------------------------------------ 스레드
    def thread_of_messages(self, message_ids: Sequence[str]) -> str | None:
        """message_ids 중 저장된 메일이 있으면 그 스레드 id (목록 앞쪽 우선)."""
        ...

    def thread_replying_to(self, message_id: str) -> str | None:
        """이 메일에 답장한(In-Reply-To 가 이 ID 인) 저장된 메일의 스레드 id."""
        ...

    def thread_by_subject(self, key: str, since: datetime) -> str | None:
        """같은 제목 열쇠이고 마지막 메일이 since 이후인 스레드 중 가장 최근 것."""
        ...

    def add_thread(self, thread: MailThread) -> None: ...

    def get_thread(self, thread_id: str) -> MailThread: ...

    def update_thread(self, thread: MailThread) -> None: ...


class MailClassificationRepository(Protocol):
    """규칙 분류 결과 (2-4, ADR 0010). `UnitOfWork.classifications` 로 쓴다."""

    def stale_threads(self, rules_hash: str, *, limit: int) -> list[str]:
        """다시 분류할 스레드: 분류된 적 없음 · 규칙 지문이 다름 · 메일 수가 바뀜. 최근 것부터."""
        ...

    def save(
        self,
        thread: ThreadClassification,
        mails: Sequence[MailClassification],
        *,
        rules_hash: str,
        mail_count: int,
        at: datetime,
    ) -> None:
        """스레드와 그 메일들의 결과를 덮어쓴다."""
        ...

    def of_thread(self, thread_id: str) -> ThreadClassification | None: ...

    def of_mails(self, thread_id: str) -> dict[str, MailClassification]:
        """스레드 안 메일의 결과: {mail_id: 결과}."""
        ...

    def of_threads(self, thread_ids: Sequence[str]) -> dict[str, MailClassification]:
        """여러 스레드 안 메일의 결과: {mail_id: 결과}."""
        ...

    def count_unclassified(self) -> int:
        """미분류(업무인데 프로젝트 없음) 스레드 수."""
        ...

    def clear(self) -> int:
        """모든 분류 결과를 지운다 (전부 다시 분류할 때). 사람의 지정은 지우지 않는다."""
        ...

    # ------------------------------------------------------------ 사람의 지정 (2-7)
    def assignment(self, thread_id: str) -> ThreadAssignment | None: ...

    def assign(self, assignment: ThreadAssignment) -> None:
        """없으면 추가, 있으면 덮어쓴다."""
        ...

    def unassign(self, thread_id: str) -> bool:
        """지정을 지운다. 지운 것이 있었는지."""
        ...


class MailDigestRepository(Protocol):
    """받은 메일 AI 정리 (ADR 0014). `UnitOfWork.digests` 로 쓴다."""

    def get(self, mail_id: str) -> MailDigest | None: ...

    def of_thread(self, thread_id: str) -> dict[str, MailDigest]:
        """스레드 안 메일의 정리 {mail_id: 정리} — 정리하지 않은 메일은 빠진다."""
        ...

    def save(self, digest: MailDigest) -> None:
        """없으면 추가, 있으면 덮어쓴다."""
        ...


class AiUsageRepository(Protocol):
    """AI 호출 사용량 (ADR 0014). `UnitOfWork.ai_usage` 로 쓴다."""

    def add(self, usage: AiUsage) -> None: ...

    def cost_since(self, at: datetime) -> float:
        """at 이후 쓴 비용 합계(달러)."""
        ...


class MailHandlingRepository(Protocol):
    """받은 메일 처리 기록 (ADR 0013). `UnitOfWork.handling` 으로 쓴다."""

    def get(self, mail_id: str) -> MailHandling | None: ...

    def of_threads(self, thread_ids: Sequence[str]) -> dict[str, MailHandling]:
        """이 스레드들 안 메일의 기록 {mail_id: 기록} — 기록이 없는 메일은 빠진다."""
        ...

    def save(self, handling: MailHandling) -> None:
        """없으면 추가, 있으면 덮어쓴다."""
        ...
