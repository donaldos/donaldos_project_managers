"""저장된 메일 리포지토리 포트 (2-2). `UnitOfWork.mails` 로 쓴다."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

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

    def find_threads(
        self, filter: MailFilter, *, since: datetime | None, limit: int
    ) -> tuple[list[ThreadSummary], bool]:
        """조건에 맞는 스레드(최근 것부터)와 더 있는지. since = 마지막 메일이 이 시각 이후."""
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
