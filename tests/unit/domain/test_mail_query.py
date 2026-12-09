"""메일 목록 조건·스레드 요약 (domain)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dpm.domain.mail import Address, Attachment, MailFolderRole
from dpm.domain.mail_query import PAGE_SIZE, MailFilter, ThreadSummary, since
from dpm.domain.mail_store import Mail, MailDirection, MailThread

NOW = datetime(2026, 12, 4, tzinfo=UTC)


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, MailFilter()),
        ({"days": "30", "page": "3"}, MailFilter(days=30, page=3)),
        ({"days": "8", "page": "0"}, MailFilter()),  # 목록에 없는 기간·0쪽
        ({"days": "-7", "page": "x"}, MailFilter()),
        ({"awaiting": "1"}, MailFilter(status="waiting")),  # 예전 주소
        ({"awaiting": "no"}, MailFilter()),
        ({"status": "done"}, MailFilter(status="done")),
        ({"status": "finished"}, MailFilter()),  # 모르는 상태
        ({"status": "reviewing", "awaiting": "1"}, MailFilter(status="reviewing")),
        ({"query": "  견적  ", "sender": " kim "}, MailFilter(query="견적", sender="kim")),
    ],
)
def test_화면_값을_조건으로(kw: dict[str, str], expected: MailFilter) -> None:
    assert MailFilter.of(**kw) == expected


def test_검색어는_길이를_자른다() -> None:
    assert len(MailFilter.of(query="가" * 500).query) == 100


def test_쪽_위치와_활성() -> None:
    assert MailFilter(page=2).offset == PAGE_SIZE
    assert not MailFilter(page=5).active
    assert MailFilter(days=7).active


def test_기간_시작() -> None:
    assert since(NOW, 0) is None
    assert since(NOW, 7) == NOW - timedelta(days=7)


def mail(n: int, *, out: bool = False, name: str = "", subject: str = "", files: int = 0) -> Mail:
    at = NOW - timedelta(hours=10 - n)
    return Mail(
        id=f"m{n}",
        account="회사",
        source_ref=f"Inbox/{n}.eml",
        folder=MailFolderRole.INBOX,
        direction=MailDirection.OUT if out else MailDirection.IN,
        message_id=f"<{n}@x>",
        thread_id="t",
        subject=subject,
        sender=Address(f"p{n}@x.example", name),
        to=(),
        cc=(),
        sent_at=at,
        in_reply_to="",
        references=(),
        size=1,
        attachments=(
            *(Attachment(f"f{i}", "a/b", 1, inline=False) for i in range(files)),
            Attachment("logo.png", "image/png", 1, inline=True),
        ),
        fetched_at=at,
    )


def summary(*mails: Mail) -> ThreadSummary:
    return ThreadSummary(MailThread("t", "", mails[0].at, mails[-1].at, len(mails)), mails)


def test_요약_속성() -> None:
    s = summary(
        mail(1, name="김과장", subject="견적"),
        mail(2, out=True),
        mail(3, subject="Re: 견적", files=1),
        mail(4, name="김과장", subject=""),
    )

    assert s.subject == "견적"  # 마지막 메일 제목이 비면 첫 메일
    assert s.awaiting_reply
    assert s.has_attachments
    assert s.participants == ("김과장", "나", "p3@x.example")


def test_본문_그림만_있으면_첨부_없음·내가_마지막이면_대기_아님() -> None:
    s = summary(mail(1), mail(2, out=True))

    assert not s.has_attachments
    assert not s.awaiting_reply
