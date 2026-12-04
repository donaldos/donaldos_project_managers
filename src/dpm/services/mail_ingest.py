"""메일 수집 (2-2): 소스에서 새 메일을 읽어 중복을 없애고 방향·스레드를 정해 저장한다.

- 묶음(batch) 하나 = 트랜잭션 하나: 메일 저장과 이어받기 위치(cursor) 갱신을 함께 commit.
  중간에 실패하면 그 묶음은 통째로 되돌리고, 다음 수집이 같은 위치부터 다시 한다.
- 소스를 읽는 동안(파일 I/O)은 DB 트랜잭션을 열어 두지 않는다.
- 첫 수집 기간: 계정을 처음 수집한 시각 - initial_days (그 기준은 바뀌지 않는다, ADR 0008).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from dpm.core.errors import MailSourceError, NotFoundError
from dpm.core.ids import new_id
from dpm.domain.mail import RawMail
from dpm.domain.mail_store import (
    Mail,
    MailAccountState,
    MailThread,
    direction_of,
    message_key,
)
from dpm.domain.threading import SUBJECT_WINDOW, is_reply_or_forward, parent_ids, subject_key
from dpm.ports.clock import Clock
from dpm.ports.mail import MailSource
from dpm.ports.uow import UnitOfWork, UnitOfWorkFactory

log = logging.getLogger(__name__)

BATCH_SIZE = 200
MAX_BATCHES = 25  # 한 번 실행에 최대 5,000통 — 나머지는 다음 실행에서


@dataclass(frozen=True, slots=True)
class AccountSource:
    source: MailSource
    initial_days: int = 30

    @property
    def name(self) -> str:
        return self.source.name


@dataclass(slots=True)
class IngestReport:
    account: str
    new: int = 0
    duplicates: int = 0
    skipped: int = 0
    new_threads: int = 0
    more: bool = False  # 한 번 실행의 한도에 걸려 남은 메일이 있음
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    def summary(self) -> str:
        text = f"{self.account}: 새 메일 {self.new} · 중복 {self.duplicates}"
        if self.skipped:
            text += f" · 건너뜀 {self.skipped}"
        if self.more:
            text += " · 남은 메일은 다음 수집에서"
        if self.error:
            text += f" · 오류: {self.error}"
        return text


class MailIngestService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        sources: Sequence[AccountSource],
        *,
        my_addresses: Callable[[], Collection[str]],
        ids: Callable[[], str] = new_id,
        batch_size: int = BATCH_SIZE,
        max_batches: int = MAX_BATCHES,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._sources = {s.name: s for s in sources}
        self._my_addresses = my_addresses
        self._ids = ids
        self._batch_size = batch_size
        self._max_batches = max_batches

    def accounts(self) -> list[str]:
        return list(self._sources)

    def run(self, account: str | None = None) -> list[IngestReport]:
        """계정 하나(또는 전부)를 수집한다. 한 계정의 오류는 보고만 하고 다음 계정으로."""
        if account is not None and account not in self._sources:
            raise NotFoundError(f"수집할 수 있는 메일 계정이 아닙니다: {account}")
        names = [account] if account is not None else list(self._sources)
        return [self._run_account(self._sources[name]) for name in names]

    # ------------------------------------------------------------ 내부

    def _run_account(self, plan: AccountSource) -> IngestReport:
        report = IngestReport(plan.name)
        mine = {a.lower() for a in self._my_addresses()}
        for _ in range(self._max_batches):
            now = self._clock.now()
            state = self._state(plan.name, now)
            not_before = state.first_fetch_at - timedelta(days=plan.initial_days)
            try:
                batch = plan.source.fetch(
                    state.cursor, now=now, not_before=not_before, limit=self._batch_size
                )
            except MailSourceError as exc:
                report.error = str(exc)
                log.warning("메일 수집 실패", extra={"account": plan.name, "error": str(exc)})
                return report
            report.skipped += len(batch.skipped)
            with self._uow_factory() as uow:
                for raw in sorted(batch.mails, key=lambda m: m.sent_at or now):
                    self._save(uow, raw, plan.name, mine, now, report)
                uow.mails.save_account(state.advanced(batch.cursor, now))
                uow.commit()
            if not batch.more:
                break
        else:
            report.more = True
        log.info("메일 수집", extra={"account": plan.name, "new": report.new})
        return report

    def _state(self, name: str, now: datetime) -> MailAccountState:
        with self._uow_factory() as uow:
            found = uow.mails.account(name)
        return found or MailAccountState(name=name, first_fetch_at=now)

    def _save(
        self,
        uow: UnitOfWork,
        raw: RawMail,
        account: str,
        mine: Collection[str],
        now: datetime,
        report: IngestReport,
    ) -> None:
        if uow.mails.has_message(message_key(raw, account)):
            report.duplicates += 1
            return
        at = raw.sent_at or now
        thread_id = self._thread(uow, raw, at, report)
        mail = Mail.from_raw(
            raw,
            id=self._ids(),
            account=account,
            thread_id=thread_id,
            direction=direction_of(raw, mine),
            fetched_at=now,
        )
        uow.mails.add(mail)
        report.new += 1

    def _thread(self, uow: UnitOfWork, raw: RawMail, at: datetime, report: IngestReport) -> str:
        """스레드 정하기 — 규칙은 `dpm.domain.threading` 문서 참고."""
        repo = uow.mails
        found = repo.thread_of_messages(parent_ids(raw.in_reply_to, raw.references))
        if found is None and raw.message_id:
            found = repo.thread_replying_to(raw.message_id)
        key = subject_key(raw.subject)
        if found is None and key and is_reply_or_forward(raw.subject):
            found = repo.thread_by_subject(key, since=at - SUBJECT_WINDOW)
        if found is None:
            thread = MailThread(id=self._ids(), subject_key=key, first_at=at, last_at=at)
            repo.add_thread(thread)
            report.new_threads += 1
            return thread.id
        repo.update_thread(repo.get_thread(found).with_mail(at))
        return found
