"""메일·스레드·계정 수집 상태 Sql 리포지토리. ORM 행은 domain 객체로 바꿔서만 내보낸다."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, String, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import Session

from dpm.adapters.db.classifications import thread_classification
from dpm.adapters.db.handling import thread_handling
from dpm.adapters.db.models import (
    MailAccountRow,
    MailRow,
    MailThreadRow,
    ThreadClassificationRow,
    ThreadHandlingRow,
)
from dpm.domain.classification import MailCategory
from dpm.domain.mail import Address, Attachment, MailFolderRole
from dpm.domain.mail_handling import HandlingStatus
from dpm.domain.mail_query import MailFilter, ThreadSummary
from dpm.domain.mail_store import Mail, MailAccountState, MailDirection, MailThread


class SqlMailRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    # ------------------------------------------------------------ 계정 수집 상태

    def account(self, name: str) -> MailAccountState | None:
        row = self._s.get(MailAccountRow, name)
        if row is None:
            return None
        return MailAccountState(
            name=row.name,
            first_fetch_at=row.first_fetch_at,
            cursor=row.cursor,
            last_fetch_at=row.last_fetch_at,
        )

    def save_account(self, state: MailAccountState) -> None:
        row = self._s.get(MailAccountRow, state.name)
        if row is None:
            row = MailAccountRow(name=state.name)
            self._s.add(row)
        row.cursor = state.cursor
        row.first_fetch_at = state.first_fetch_at
        row.last_fetch_at = state.last_fetch_at
        self._s.flush()

    # ------------------------------------------------------------ 메일

    def has_message(self, message_id: str) -> bool:
        stmt = select(MailRow.id).where(MailRow.message_id == message_id).limit(1)
        return self._s.scalar(stmt) is not None

    def add(self, mail: Mail) -> None:
        self._s.add(
            MailRow(
                id=mail.id,
                account=mail.account,
                source_ref=mail.source_ref,
                folder=mail.folder.value,
                direction=mail.direction.value,
                message_id=mail.message_id,
                thread_id=mail.thread_id,
                subject=mail.subject,
                from_email=mail.sender.email if mail.sender else "",
                from_name=mail.sender.name if mail.sender else "",
                to_addrs=_addrs_out(mail.to),
                cc_addrs=_addrs_out(mail.cc),
                sent_at=mail.sent_at,
                in_reply_to=mail.in_reply_to,
                references=list(mail.references),
                size=mail.size,
                attachments=[_attachment_out(a) for a in mail.attachments],
                fetched_at=mail.fetched_at,
            )
        )
        self._s.flush()

    def get(self, mail_id: str) -> Mail:
        row = self._s.get(MailRow, mail_id)
        if row is None:
            raise LookupError(f"메일이 없습니다: {mail_id}")
        return _mail(row)

    def in_thread(self, thread_id: str) -> list[Mail]:
        stmt = (
            select(MailRow)
            .where(MailRow.thread_id == thread_id)
            .order_by(func.coalesce(MailRow.sent_at, MailRow.fetched_at), MailRow.id)
        )
        return [_mail(r) for r in self._s.scalars(stmt)]

    def latest(self, limit: int = 50) -> list[Mail]:
        at = func.coalesce(MailRow.sent_at, MailRow.fetched_at)
        stmt = select(MailRow).order_by(at.desc(), MailRow.id).limit(limit)
        return [_mail(r) for r in self._s.scalars(stmt)]

    def count(self) -> int:
        return int(self._s.scalar(select(func.count()).select_from(MailRow)) or 0)

    def find_threads(
        self, filter: MailFilter, *, since: datetime | None, limit: int
    ) -> tuple[list[ThreadSummary], bool]:
        tc = ThreadClassificationRow
        th = ThreadHandlingRow
        stmt = (
            select(MailThreadRow, tc, th)
            .outerjoin(tc, tc.thread_id == MailThreadRow.id)
            .outerjoin(th, th.thread_id == MailThreadRow.id)
            .order_by(MailThreadRow.last_at.desc(), MailThreadRow.id)
        )
        if since is not None:
            stmt = stmt.where(MailThreadRow.last_at >= since)
        if filter.project:
            stmt = stmt.where(tc.project_id == filter.project)
        if filter.unclassified:
            stmt = stmt.where(tc.category == MailCategory.WORK.value, tc.project_id.is_(None))
        matches = []
        if filter.query:
            pattern = _like(filter.query)
            matches.append(
                or_(
                    MailRow.subject.like(pattern, escape="\\"),
                    MailRow.from_email.like(pattern, escape="\\"),
                    MailRow.from_name.like(pattern, escape="\\"),
                    cast(MailRow.to_addrs, String).like(pattern, escape="\\"),
                    cast(MailRow.cc_addrs, String).like(pattern, escape="\\"),
                )
            )
        if filter.sender:
            pattern = _like(filter.sender)
            matches.append(
                or_(
                    MailRow.from_email.like(pattern, escape="\\"),
                    MailRow.from_name.like(pattern, escape="\\"),
                )
            )
        for cond in matches:
            stmt = stmt.where(
                exists().where(
                    MailRow.thread_id == MailThreadRow.id, MailRow.deleted_at.is_(None), cond
                )
            )
        if filter.status:
            stmt = stmt.where(_status_expr() == filter.status)
        rows = list(self._s.execute(stmt.offset(filter.offset).limit(limit + 1)).all())
        has_more = len(rows) > limit
        threads = [_thread(r) for r, _, _ in rows[:limit]]
        classes = {r.id: thread_classification(c) for r, c, _ in rows[:limit] if c is not None}
        handling = {r.id: thread_handling(h) for r, _, h in rows[:limit] if h is not None}
        by_thread: dict[str, list[Mail]] = {t.id: [] for t in threads}
        if threads:
            mail_stmt = (
                select(MailRow)
                .where(MailRow.thread_id.in_(list(by_thread)), MailRow.deleted_at.is_(None))
                .order_by(_at(), MailRow.id)
            )
            for row in self._s.scalars(mail_stmt):
                by_thread[row.thread_id].append(_mail(row))
        items = [
            ThreadSummary(t, tuple(by_thread[t.id]), classes.get(t.id), handling=handling.get(t.id))
            for t in threads
            if by_thread[t.id]
        ]
        return items, has_more

    # ------------------------------------------------------------ 스레드

    def thread_of_messages(self, message_ids: Sequence[str]) -> str | None:
        if not message_ids:
            return None
        stmt = select(MailRow.message_id, MailRow.thread_id).where(
            MailRow.message_id.in_(list(message_ids))
        )
        found = {mid: tid for mid, tid in self._s.execute(stmt)}
        for mid in message_ids:
            if mid in found:
                return found[mid]
        return None

    def thread_replying_to(self, message_id: str) -> str | None:
        stmt = (
            select(MailRow.thread_id)
            .where(MailRow.in_reply_to == message_id)
            .order_by(MailRow.fetched_at)
            .limit(1)
        )
        return self._s.scalar(stmt)

    def thread_by_subject(self, key: str, since: datetime) -> str | None:
        stmt = (
            select(MailThreadRow.id)
            .where(MailThreadRow.subject_key == key, MailThreadRow.last_at >= since)
            .order_by(MailThreadRow.last_at.desc())
            .limit(1)
        )
        return self._s.scalar(stmt)

    def add_thread(self, thread: MailThread) -> None:
        self._s.add(
            MailThreadRow(
                id=thread.id,
                subject_key=thread.subject_key,
                first_at=thread.first_at,
                last_at=thread.last_at,
                mail_count=thread.mail_count,
            )
        )
        self._s.flush()

    def get_thread(self, thread_id: str) -> MailThread:
        row = self._s.get(MailThreadRow, thread_id)
        if row is None:
            raise LookupError(f"스레드가 없습니다: {thread_id}")
        return _thread(row)

    def update_thread(self, thread: MailThread) -> None:
        row = self._s.get(MailThreadRow, thread.id)
        if row is None:
            raise LookupError(f"스레드가 없습니다: {thread.id}")
        row.first_at = thread.first_at
        row.last_at = thread.last_at
        row.mail_count = thread.mail_count
        self._s.flush()


def _status_expr() -> ColumnElement[str]:
    """지금 처리 상태 (domain.mail_handling.effective_status 와 같은 규칙, 상태 없음 = '').

    find_threads 의 select 에 ThreadHandlingRow 가 outer join 되어 있어야 한다.
    """
    th = ThreadHandlingRow
    live = (MailRow.thread_id == MailThreadRow.id, MailRow.deleted_at.is_(None))
    last_direction = (
        select(MailRow.direction)
        .where(*live)
        .order_by(_at().desc(), MailRow.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    last_received = (
        select(func.max(MailRow.fetched_at))
        .where(*live, MailRow.direction == MailDirection.IN.value)
        .scalar_subquery()
    )
    waiting = HandlingStatus.WAITING.value
    return case(
        (
            and_(th.status == HandlingStatus.DONE.value, last_received > th.updated_at),
            waiting,
        ),
        (th.status.is_not(None), th.status),
        (last_direction == MailDirection.IN.value, waiting),
        else_="",
    )


def _at() -> ColumnElement[datetime]:
    """메일 시각: 메일 날짜, 없으면 수집 시각."""
    return func.coalesce(MailRow.sent_at, MailRow.fetched_at)


def _like(text: str) -> str:
    """LIKE 패턴 — 사용자가 친 %·_ 는 글자 그대로."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _thread(row: MailThreadRow) -> MailThread:
    return MailThread(
        id=row.id,
        subject_key=row.subject_key,
        first_at=row.first_at,
        last_at=row.last_at,
        mail_count=row.mail_count,
    )


def _addrs_out(addrs: tuple[Address, ...]) -> list[list[str]]:
    return [[a.email, a.name] for a in addrs]


def _addrs_in(value: list[list[str]]) -> tuple[Address, ...]:
    return tuple(Address(email=e, name=n) for e, n in value)


def _attachment_out(a: Attachment) -> dict[str, Any]:
    return {
        "filename": a.filename,
        "content_type": a.content_type,
        "size": a.size,
        "inline": a.inline,
    }


def _mail(row: MailRow) -> Mail:
    sender = Address(row.from_email, row.from_name) if row.from_email or row.from_name else None
    return Mail(
        id=row.id,
        account=row.account,
        source_ref=row.source_ref,
        folder=MailFolderRole(row.folder),
        direction=MailDirection(row.direction),
        message_id=row.message_id,
        thread_id=row.thread_id,
        subject=row.subject,
        sender=sender,
        to=_addrs_in(row.to_addrs),
        cc=_addrs_in(row.cc_addrs),
        sent_at=row.sent_at,
        in_reply_to=row.in_reply_to,
        references=tuple(row.references),
        size=row.size,
        attachments=tuple(Attachment(**a) for a in row.attachments),
        fetched_at=row.fetched_at,
    )
