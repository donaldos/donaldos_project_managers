"""메일 목록 조회(find_threads) — 정렬·쪽 나누기·LIKE 특수문자·응답 대기·지운 메일 제외."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.domain.mail import Address, MailFolderRole
from dpm.domain.mail_query import PAGE_SIZE, MailFilter
from dpm.domain.mail_store import Mail, MailDirection, MailThread

T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)


def mail(
    mid: str, thread: str, at: datetime, *, subject: str = "", out: bool = False, sender: str = ""
) -> Mail:
    return Mail(
        id=f"m-{mid}",
        account="회사",
        source_ref=f"Inbox/{mid}.eml",
        folder=MailFolderRole.SENT if out else MailFolderRole.INBOX,
        direction=MailDirection.OUT if out else MailDirection.IN,
        message_id=f"<{mid}@x>",
        thread_id=thread,
        subject=subject or mid,
        sender=Address(sender or f"{mid}@client.example", ""),
        to=(),
        cc=(),
        sent_at=at,
        in_reply_to="",
        references=(),
        size=100,
        attachments=(),
        fetched_at=at,
    )


def seed(uow_factory: SqlAlchemyUnitOfWorkFactory, *mails: Mail) -> None:
    with uow_factory() as uow:
        threads: dict[str, MailThread] = {}
        for m in mails:
            t = threads.get(m.thread_id)
            threads[m.thread_id] = (
                t.with_mail(m.at) if t else MailThread(m.thread_id, m.subject, m.at, m.at)
            )
        for t in threads.values():
            uow.mails.add_thread(t)
        for m in mails:
            uow.mails.add(m)
        uow.commit()


def find(
    uow_factory: SqlAlchemyUnitOfWorkFactory, flt: MailFilter, *, limit: int = 50
) -> tuple[list[str], bool]:
    with uow_factory() as uow:
        items, more = uow.mails.find_threads(flt, since=None, limit=limit)
    return [s.thread.id for s in items], more


def test_최근_스레드부터_쪽을_나눈다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    n = PAGE_SIZE + 2
    seed(uow_factory, *(mail(f"a{i}", f"t{i:03}", T0 + timedelta(hours=i)) for i in range(n)))

    first, more = find(uow_factory, MailFilter(), limit=PAGE_SIZE)
    assert (first[:2], len(first), more) == ([f"t{n - 1:03}", f"t{n - 2:03}"], PAGE_SIZE, True)
    assert find(uow_factory, MailFilter(page=2), limit=PAGE_SIZE) == (["t001", "t000"], False)


def test_LIKE_특수문자는_글자_그대로(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    seed(
        uow_factory,
        mail("a", "t1", T0, subject="진행률 100%"),
        mail("b", "t2", T0, subject="진행률 1000"),
        mail("c", "t3", T0, subject="file_name"),
        mail("d", "t4", T0, subject="fileXname"),
    )

    assert find(uow_factory, MailFilter(query="100%"))[0] == ["t1"]
    assert find(uow_factory, MailFilter(query="file_"))[0] == ["t3"]


def test_응답_대기는_마지막_메일이_받은_메일(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    seed(
        uow_factory,
        mail("q1", "t1", T0),
        mail("r1", "t1", T0 + timedelta(hours=1), out=True),  # 답함
        mail("q2", "t2", T0),
        mail("r2", "t2", T0 + timedelta(hours=1), out=True),
        mail("q3", "t2", T0 + timedelta(hours=2)),  # 다시 질문 → 대기
    )

    assert find(uow_factory, MailFilter(awaiting=True))[0] == ["t2"]


def test_보낸_사람_조건은_스레드_안_아무_메일이나(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    seed(
        uow_factory,
        mail("a", "t1", T0, sender="kim@client.example"),
        mail("b", "t1", T0 + timedelta(hours=1), sender="lee@partner.example"),
        mail("c", "t2", T0, sender="park@other.example"),
    )

    assert find(uow_factory, MailFilter(sender="KIM@"))[0] == ["t1"]  # 대소문자 무시
    assert find(uow_factory, MailFilter(sender="lee", query="a"))[0] == ["t1"]
