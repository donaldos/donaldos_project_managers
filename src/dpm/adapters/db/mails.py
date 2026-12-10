"""메일·스레드·계정 수집 상태 Sql 리포지토리. ORM 행은 domain 객체로 바꿔서만 내보낸다."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, String, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from dpm.adapters.db.classifications import thread_classification
from dpm.adapters.db.handling import mail_handling
from dpm.adapters.db.models import (
    MailAccountRow,
    MailHandlingRow,
    MailRow,
    MailThreadRow,
    ThreadClassificationRow,
)
from dpm.domain.classification import MailCategory
from dpm.domain.mail import Address, Attachment, MailFolderRole
from dpm.domain.mail_handling import HandlingStatus, MailHandling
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

    def open_mails(
        self, *, limit: int, mail_id: str | None = None
    ) -> list[tuple[Mail, HandlingStatus]]:
        """처리함: 업무 스레드의 받은 메일 중 응답 대기·검토 중. 응답 대기 먼저, 최근 메일부터."""
        state = _open_state()
        stmt = _open_select(select(MailRow, state))
        if mail_id is not None:
            stmt = stmt.where(MailRow.id == mail_id)
        stmt = stmt.order_by(
            (state == HandlingStatus.REVIEWING.value), _at().desc(), MailRow.id
        ).limit(limit)
        # 상태는 _open_select 의 조건 때문에 늘 waiting/reviewing 이다
        return [(_mail(r), HandlingStatus(str(s))) for r, s in self._s.execute(stmt)]

    def count_open(self) -> int:
        return int(self._s.scalar(_open_select(select(func.count(MailRow.id)))) or 0)

    def find_threads(
        self, filter: MailFilter, *, since: datetime | None, limit: int
    ) -> tuple[list[ThreadSummary], bool]:
        tc = ThreadClassificationRow
        stmt = (
            select(MailThreadRow, tc)
            .outerjoin(tc, tc.thread_id == MailThreadRow.id)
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
            stmt = stmt.where(_status_filter(filter.status))
        rows = list(self._s.execute(stmt.offset(filter.offset).limit(limit + 1)).all())
        has_more = len(rows) > limit
        threads = [_thread(r) for r, _ in rows[:limit]]
        classes = {r.id: thread_classification(c) for r, c in rows[:limit] if c is not None}
        by_thread: dict[str, list[Mail]] = {t.id: [] for t in threads}
        handling: dict[str, dict[str, MailHandling]] = {t.id: {} for t in threads}
        if threads:
            mail_stmt = (
                select(MailRow)
                .where(MailRow.thread_id.in_(list(by_thread)), MailRow.deleted_at.is_(None))
                .order_by(_at(), MailRow.id)
            )
            for row in self._s.scalars(mail_stmt):
                by_thread[row.thread_id].append(_mail(row))
            handled = (
                select(MailHandlingRow, MailRow.thread_id)
                .join(MailRow, MailRow.id == MailHandlingRow.mail_id)
                .where(MailRow.thread_id.in_(list(by_thread)))
            )
            for h, thread_id in self._s.execute(handled):
                handling[thread_id][h.mail_id] = mail_handling(h)
        items = [
            ThreadSummary(t, tuple(by_thread[t.id]), classes.get(t.id), handling=handling[t.id])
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


def _has_status(status: HandlingStatus) -> ColumnElement[bool]:
    """스레드에 이 처리 상태인 메일이 있는지 (domain.mail_handling.mail_statuses 와 같은 규칙).

    MailThreadRow 가 바깥 select 에 있어야 한다.
    """
    m = aliased(MailRow)
    o = aliased(MailRow)
    h = MailHandlingRow
    m_at = func.coalesce(m.sent_at, m.fetched_at)
    o_at = func.coalesce(o.sent_at, o.fetched_at)
    replied = exists().where(
        o.thread_id == m.thread_id,
        o.deleted_at.is_(None),
        o.direction == MailDirection.OUT.value,
        or_(o_at > m_at, and_(o_at == m_at, o.id > m.id)),
    )
    if status is HandlingStatus.WAITING:
        state = or_(h.status == status.value, and_(h.status.is_(None), ~replied))
    else:
        state = h.status == status.value
    return exists(
        select(m.id)
        .outerjoin(h, h.mail_id == m.id)
        .where(
            m.thread_id == MailThreadRow.id,
            m.deleted_at.is_(None),
            m.direction == MailDirection.IN.value,
            state,
        )
    )


def _replied_after(m: Any) -> ColumnElement[bool]:
    """메일 m 뒤에 같은 스레드에서 내가 보낸 메일이 있는지."""
    o = aliased(MailRow)
    m_at = func.coalesce(m.sent_at, m.fetched_at)
    o_at = func.coalesce(o.sent_at, o.fetched_at)
    return exists().where(
        o.thread_id == m.thread_id,
        o.deleted_at.is_(None),
        o.direction == MailDirection.OUT.value,
        or_(o_at > m_at, and_(o_at == m_at, o.id > m.id)),
    )


def _open_state() -> ColumnElement[str | None]:
    """받은 메일의 지금 상태 (domain.mail_handling.mail_statuses 와 같은 규칙) — 답했으면 NULL."""
    h = MailHandlingRow
    return case(
        (h.status.is_not(None), h.status),
        (~_replied_after(MailRow), HandlingStatus.WAITING.value),
        else_=None,
    )


def _open_select[T: Any](stmt: T) -> T:
    """처리함 조건: 업무 스레드 · 받은 메일 · 지우지 않음 · 응답 대기나 검토 중."""
    h, tc = MailHandlingRow, ThreadClassificationRow
    open_ = (HandlingStatus.WAITING.value, HandlingStatus.REVIEWING.value)
    return (  # type: ignore[no-any-return]
        stmt.select_from(MailRow)
        .join(tc, tc.thread_id == MailRow.thread_id)
        .outerjoin(h, h.mail_id == MailRow.id)
        .where(
            tc.category == MailCategory.WORK.value,
            MailRow.direction == MailDirection.IN.value,
            MailRow.deleted_at.is_(None),
            _open_state().in_(open_),
        )
    )


def _status_filter(status: str) -> ColumnElement[bool]:
    """스레드 상태 = 응답 대기 > 검토 중 > 완료 순으로 이긴다."""
    order = [HandlingStatus.WAITING, HandlingStatus.REVIEWING, HandlingStatus.DONE]
    target = HandlingStatus(status)
    higher = order[: order.index(target)]
    return and_(_has_status(target), *(~_has_status(s) for s in higher))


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
