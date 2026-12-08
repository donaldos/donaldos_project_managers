"""IMAP 메일 소스 (ADR 0011) — 가짜 IMAP 서버로 Gmail 라벨 수집을 확인한다."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from dpm.adapters.mail.imap_source import ImapSource
from dpm.core.errors import MailSourceError
from dpm.domain.mail import MailFolderRole
from tests.fakes.clock import DEFAULT_NOW
from tests.fakes.eml import eml_bytes
from tests.fakes.imap import FakeImapServer

LABEL = "페르소나에이아이"
SENT = "[Gmail]/보낸편지함"
NOW = DEFAULT_NOW
NOT_BEFORE = NOW - timedelta(days=30)
PDF_NAME = b"=?UTF-8?B?6rCV7J2Y?=.pdf"  # '강의.pdf'
PDF = [
    *(b"application", b"pdf", [b"name", PDF_NAME], None, None, b"base64", b"4000", None),
    [b"attachment", [b"filename", PDF_NAME]],
    None,
]
MIXED = [
    [b"text", b"plain", [b"charset", b"utf-8"], None, None, b"7bit", b"5", b"1"],
    PDF,
    b"mixed",
]


def mail(n: int, *, days_ago: float = 1, in_reply_to: str = "") -> bytes:
    when = NOW - timedelta(days=days_ago)
    extra = f"In-Reply-To: <m{in_reply_to}@x>".encode() if in_reply_to else b""
    return eml_bytes(
        message_id=f"<m{n}@x>", date=when.strftime("%a, %d %b %Y %H:%M:%S +0000"), extra=extra
    )


def at(days_ago: float) -> datetime:
    return NOW - timedelta(days=days_ago)


@pytest.fixture
def server() -> FakeImapServer:
    s = FakeImapServer()
    s.folder("INBOX")
    s.folder(LABEL)
    s.folder("[Gmail]", flags=["\\NOSELECT"])
    s.folder(SENT, flags=["\\SENT"])
    return s


def source(server: FakeImapServer, **kw: object) -> ImapSource:
    return ImapSource("개인", server.connect, inbox=LABEL, **kw)  # type: ignore[arg-type]


def fetch(src: ImapSource, cursor: str | None = None, **kw: object):  # type: ignore[no-untyped-def]
    return src.fetch(cursor, now=NOW, not_before=NOT_BEFORE, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 받은 쪽(라벨)


def test_라벨_폴더의_첫_수집_기간_메일만_헤더와_첨부_메타로_가져온다(
    server: FakeImapServer,
) -> None:
    server.add("INBOX", mail(9), date=at(1))  # 라벨이 아닌 받은편지함 — 읽지 않음
    server.add(LABEL, mail(1, days_ago=40), date=at(40))
    uid = server.add(LABEL, mail(2), date=at(1), bodystructure=MIXED)

    batch = fetch(source(server))

    assert [m.message_id for m in batch.mails] == ["m2@x"]
    got = batch.mails[0]
    assert got.folder is MailFolderRole.INBOX
    assert got.ref == f"{LABEL}/1-{uid}"
    assert got.size > 0
    assert [(a.filename, a.size, a.inline) for a in got.attachments] == [("강의.pdf", 3000, False)]
    assert batch.more is False
    assert server.closed == server.opened == 1


def test_메일함은_읽기_전용으로만_묻는다(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(1))
    src = source(server)
    batch = fetch(src)
    src.original(batch.mails[0].ref)

    assert server.fetch_items
    for items in server.fetch_items:
        assert "BODY[" not in items.replace("BODY.PEEK[", "")  # 읽음 표시를 남기는 BODY[] 금지


def test_커서로_이어받으면_새_메일만(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(2))
    src = source(server)
    first = fetch(src)
    server.add(LABEL, mail(2), date=at(0))

    second = fetch(src, first.cursor)
    third = fetch(src, second.cursor)

    assert [m.message_id for m in second.mails] == ["m2@x"]
    assert third.mails == ()
    assert third.cursor == second.cursor


def test_한도에_걸리면_more_로_나눠_가져온다(server: FakeImapServer) -> None:
    for n in range(5):
        server.add(LABEL, mail(n), date=at(1))
    server.add(SENT, mail(50), date=at(1))
    src = source(server, chunk=2)

    first = fetch(src, limit=3)
    second = fetch(src, first.cursor, limit=3)

    assert (len(first.mails), first.more) == (3, True)
    assert [m.message_id for m in second.mails] == ["m3@x", "m4@x"]
    assert second.more is False


def test_UIDVALIDITY_가_바뀌면_첫_수집_기간부터_다시_훑는다(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(1))
    src = source(server)
    first = fetch(src)
    server.add(LABEL, mail(2), date=at(0))
    server.rebuild(LABEL)

    again = fetch(src, first.cursor)

    assert [m.message_id for m in again.mails] == ["m1@x", "m2@x"]  # 중복은 수집 쪽이 거른다
    assert again.mails[0].ref.startswith(f"{LABEL}/2-")


def test_라벨이_없으면_있는_폴더_이름과_함께_오류(server: FakeImapServer) -> None:
    src = ImapSource("개인", server.connect, inbox="없는라벨")

    with pytest.raises(MailSourceError, match="없는라벨") as info:
        fetch(src)

    assert LABEL in str(info.value)
    assert server.closed == 1


def test_라벨_이름은_대소문자를_무시한다() -> None:
    s = FakeImapServer()
    s.folder("Work/Client")
    s.add("Work/Client", mail(1), date=at(1))

    batch = fetch(ImapSource("개인", s.connect, inbox="work/client"))

    assert batch.mails[0].ref.startswith("Work/Client/")


def test_잘못된_커서는_거부한다(server: FakeImapServer) -> None:
    with pytest.raises(MailSourceError, match="커서"):
        fetch(source(server), "v1:123|a.eml")


def test_로그인_실패는_MailSourceError(server: FakeImapServer) -> None:
    server.fail_login = True

    with pytest.raises(MailSourceError, match="로그인"):
        fetch(source(server))


# ---------------------------------------------------------------- 보낸 쪽


def test_Gmail_이면_라벨_대화에_속한_내_답장만_가져온다(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(3), thread="T1")
    server.add(SENT, mail(2, in_reply_to="1"), date=at(2), thread="T1")
    server.add(SENT, mail(3), date=at(2), thread="T9")  # 라벨과 상관없는 개인 메일

    batch = fetch(source(server))

    assert [(m.message_id, m.folder) for m in batch.mails] == [
        ("m1@x", MailFolderRole.INBOX),
        ("m2@x", MailFolderRole.SENT),
    ]
    assert batch.mails[1].ref.startswith(f"{SENT}/")


def test_지나간_보낸메일은_다시_보지_않고_새_답장만(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(3), thread="T1")
    server.add(SENT, mail(3), date=at(2), thread="T9")
    src = source(server)
    first = fetch(src)
    server.add(SENT, mail(4), date=at(0), thread="T1")

    second = fetch(src, first.cursor)

    assert [m.message_id for m in first.mails] == ["m1@x"]
    assert [m.message_id for m in second.mails] == ["m4@x"]


def test_보낸메일이_한도에_걸리면_다음에_이어서(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(3), thread="T1")
    for n in range(2, 5):
        server.add(SENT, mail(n), date=at(2), thread="T1")
    src = source(server)

    first = fetch(src, limit=2)
    second = fetch(src, first.cursor, limit=2)

    assert ([m.message_id for m in first.mails], first.more) == (["m1@x", "m2@x"], True)
    assert ([m.message_id for m in second.mails], second.more) == (["m3@x", "m4@x"], False)


def test_Gmail_이_아니면_보낸편지함_전체() -> None:
    s = FakeImapServer(gmail=False)
    s.folder("Projects")
    s.folder("Sent Items")  # 플래그 없음 → 흔한 이름으로 찾는다
    s.add("Projects", mail(1), date=at(1))
    s.add("Sent Items", mail(2), date=at(1))

    batch = fetch(ImapSource("회사", s.connect, inbox="Projects"))

    assert [m.message_id for m in batch.mails] == ["m1@x", "m2@x"]


def test_보낸편지함을_찾지_못하면_받은_쪽만() -> None:
    s = FakeImapServer()
    s.add(LABEL, mail(1), date=at(1))

    batch = fetch(ImapSource("개인", s.connect, inbox=LABEL))

    assert [m.message_id for m in batch.mails] == ["m1@x"]


# ---------------------------------------------------------------- 원문


def test_원문과_본문은_볼_때만_받는다(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1), date=at(1))
    src = source(server)
    ref = fetch(src).mails[0].ref

    assert src.original(ref) == mail(1)
    assert "hello" in src.body(ref).text


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ("INBOX/1-1", "수집 대상이 아닌 폴더"),
        (f"{LABEL}/7-1", "다시 만들어져"),
        (f"{LABEL}/1-99", "원문이 메일함에 없습니다"),
        ("엉뚱한값", "형식"),
    ],
)
def test_원문_위치가_맞지_않으면_오류(server: FakeImapServer, ref: str, message: str) -> None:
    server.add("INBOX", mail(9), date=at(1))
    server.add(LABEL, mail(1), date=at(1))

    with pytest.raises(MailSourceError, match=message):
        source(server).original(ref)


# ---------------------------------------------------------------- 점검


def test_probe_는_폴더별_수와_최근_메일을_본다(server: FakeImapServer) -> None:
    server.add(LABEL, mail(1, days_ago=40), date=at(40))
    server.add(LABEL, mail(2, days_ago=1), date=at(1))
    server.add(SENT, mail(3), date=at(1))

    probe = source(server).probe(now=NOW, recent_days=30)

    assert [(f.role, f.location, f.count) for f in probe.folders] == [
        (MailFolderRole.INBOX, LABEL, 2),
        (MailFolderRole.SENT, SENT, 1),
    ]
    assert probe.recent == 1
    assert probe.sample_ok is True
    assert probe.newest_at is not None and probe.newest_at.date() == at(1).date()
    assert probe.notes == ()


def test_probe_는_라벨이_없으면_알려_준다(server: FakeImapServer) -> None:
    probe = ImapSource("개인", server.connect, inbox="없는라벨").probe(now=NOW, recent_days=30)

    assert probe.total == 0  # 보낸편지함만 찾음 (0통)
    assert any("없는라벨" in n for n in probe.notes)
