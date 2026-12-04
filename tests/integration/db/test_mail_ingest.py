"""메일 수집 서비스 — 임시 SQLite + 임시 폴더의 가짜 eml (실제 메일 없음)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.adapters.mail.eml_dir import EmlDirSource
from dpm.domain.mail_store import NO_ID_PREFIX, Mail, MailDirection
from dpm.services.mail_ingest import AccountSource, MailIngestService
from tests.fakes.clock import FixedClock
from tests.fakes.eml import b_word, eml_bytes, eml_with_attachment, write_eml

ME = "me@us.example"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "MailBackup"


def put(root: Path, clock: FixedClock, ref: str, *, minutes: float = 10, **kw: str) -> None:
    write_eml(root, ref, eml_bytes(**kw), mtime=clock.now() - timedelta(minutes=minutes))


def service(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    clock: FixedClock,
    *roots: Path,
    **kw: int,
) -> MailIngestService:
    plans = [
        AccountSource(EmlDirSource(f"계정{i}" if i else "회사", r), initial_days=30)
        for i, r in enumerate(roots)
    ]
    return MailIngestService(uow_factory, clock, plans, my_addresses=lambda: {ME}, **kw)


def mails(uow_factory: SqlAlchemyUnitOfWorkFactory) -> dict[str, Mail]:
    """message_id → Mail."""
    with uow_factory() as uow:
        assert uow.mails.count() < 1000
        return {m.message_id: m for m in uow.mails.latest(1000)}


def test_중복을_없애고_방향과_스레드를_정해_저장한다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    put(root, clock, "Inbox/a.eml", message_id="<a@x>", minutes=50)
    put(
        root,
        clock,
        "Sent/b.eml",
        message_id="<b@x>",
        sender=f"Me <{ME}>",
        subject="Re: " + b_word("프로젝트 회의"),
        extra=b"In-Reply-To: <a@x>\r\nReferences: <a@x>",
        date="Thu, 03 Dec 2026 11:00:00 +0900",
        minutes=40,
    )
    # 답장 표시만 있고 헤더가 없는 메일 → 제목으로 같은 스레드
    put(
        root,
        clock,
        "Inbox/c.eml",
        message_id="<c@x>",
        subject="RE: " + b_word("프로젝트 회의"),
        date="Thu, 03 Dec 2026 12:00:00 +0900",
        minutes=30,
    )
    # 표시 없는 같은 제목은 묶지 않는다
    put(root, clock, "Inbox/d.eml", message_id="<d@x>", minutes=20)
    # 나에게 보낸 메일: 받은·보낸 양쪽에 같은 Message-ID
    self_mail = {"message_id": "<self@x>", "sender": ME, "to": ME, "subject": "memo"}
    put(root, clock, "Inbox/self.eml", minutes=15, **self_mail)
    put(root, clock, "Sent/self.eml", minutes=15, **self_mail)

    [report] = service(uow_factory, clock, root).run()

    assert (report.new, report.duplicates, report.new_threads, report.ok) == (5, 1, 3, True)
    saved = mails(uow_factory)
    a, b, c, d = (saved[k] for k in ("a@x", "b@x", "c@x", "d@x"))
    assert a.thread_id == b.thread_id == c.thread_id != d.thread_id
    assert (a.direction, b.direction, saved["self@x"].direction) == (
        MailDirection.IN,
        MailDirection.OUT,
        MailDirection.OUT,  # 보낸 사람이 나
    )
    assert a.subject == "프로젝트 회의" and a.source_ref == "Inbox/a.eml"
    with uow_factory() as uow:
        thread = uow.mails.get_thread(a.thread_id)
        assert [m.message_id for m in uow.mails.in_thread(a.thread_id)] == ["a@x", "b@x", "c@x"]
    assert (thread.mail_count, thread.subject_key) == (3, "프로젝트 회의")
    assert thread.last_at == c.sent_at


def test_다시_수집하면_새_파일만_읽는다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    put(root, clock, "Inbox/a.eml", message_id="<a@x>")
    svc = service(uow_factory, clock, root)
    svc.run()

    [again] = svc.run()
    assert (again.new, again.duplicates) == (0, 0)

    clock.advance(minutes=30)
    put(root, clock, "Inbox/b.eml", message_id="<b@x>", minutes=5)
    [later] = svc.run()
    assert later.new == 1
    with uow_factory() as uow:
        state = uow.mails.account("회사")
    assert state is not None and state.last_fetch_at == clock.now()


def test_늦게_온_원글은_먼저_온_답장의_스레드로(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    put(root, clock, "Inbox/reply.eml", message_id="<r@x>", extra=b"In-Reply-To: <p@x>")
    svc = service(uow_factory, clock, root)
    svc.run()

    clock.advance(minutes=30)
    put(root, clock, "Inbox/parent.eml", message_id="<p@x>", minutes=5)
    svc.run()

    saved = mails(uow_factory)
    assert saved["p@x"].thread_id == saved["r@x"].thread_id


def test_첫_수집_기간은_처음_수집한_시각_기준으로_고정된다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    put(root, clock, "Inbox/old.eml", message_id="<old@x>", date="Sat, 24 Oct 2026 10:00 +0900")
    put(root, clock, "Inbox/new.eml", message_id="<new@x>")
    svc = service(uow_factory, clock, root)
    first_run = clock.now()

    [report] = svc.run()

    assert report.new == 1 and set(mails(uow_factory)) == {"new@x"}
    clock.advance(days=20)
    svc.run()
    with uow_factory() as uow:
        state = uow.mails.account("회사")
    assert state is not None and state.first_fetch_at == first_run


def test_Message_ID_없는_메일은_원문_위치로_한_번만(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    put(root, clock, "Inbox/noid.eml", message_id="")
    svc = service(uow_factory, clock, root)
    svc.run()

    clock.advance(minutes=30)
    put(root, clock, "Inbox/noid.eml", message_id="", minutes=5)  # 다시 저장돼 시각만 바뀜
    [again] = svc.run()

    assert (again.new, again.duplicates) == (0, 1)
    [key] = mails(uow_factory)
    assert key.startswith(NO_ID_PREFIX)


def test_한_번에_읽는_양을_넘으면_다음_실행으로_이어간다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    for i in range(5):
        put(root, clock, f"Inbox/{i}.eml", message_id=f"<{i}@x>", minutes=50 - i)
    svc = service(uow_factory, clock, root, batch_size=2, max_batches=2)

    [first] = svc.run()
    [second] = svc.run()

    assert (first.new, first.more) == (4, True)
    assert "다음 수집" in first.summary()
    assert (second.new, second.more) == (1, False)


def test_한_계정의_오류는_보고하고_다른_계정은_계속한다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path, tmp_path: Path
) -> None:
    put(root, clock, "Inbox/a.eml", message_id="<a@x>")

    broken, ok = service(uow_factory, clock, tmp_path / "없음", root).run()

    assert not broken.ok and "메일 폴더가 없습니다" in broken.summary()
    assert ok.ok and ok.new == 1


def test_첨부_메타데이터를_저장한다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, root: Path
) -> None:
    header = f'filename="{b_word("견적서.pdf")}"'
    write_eml(
        root, "Inbox/att.eml", eml_with_attachment(header), mtime=clock.now() - timedelta(minutes=5)
    )

    service(uow_factory, clock, root).run()

    [mail] = mails(uow_factory).values()
    inline, pdf = mail.attachments
    assert (pdf.filename, pdf.content_type, pdf.inline) == ("견적서.pdf", "application/pdf", False)
    assert pdf.size == 700
    assert (inline.filename, inline.inline) == ("logo.png", True)
