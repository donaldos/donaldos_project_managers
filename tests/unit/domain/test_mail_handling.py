"""메일 처리 기록 (ADR 0013) — 입력 검증과 지금 상태 판정."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.domain.mail import Address, MailFolderRole
from dpm.domain.mail_handling import (
    NOTE_MAX,
    HandlingStatus,
    ResolutionMethod,
    ThreadHandling,
    effective_status,
    reopened,
)
from dpm.domain.mail_store import Mail, MailDirection

NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)


def mail(n: int, *, out: bool = False, fetched: datetime = NOW) -> Mail:
    return Mail(
        id=f"m{n}",
        account="회사",
        source_ref=f"Inbox/{n}.eml",
        folder=MailFolderRole.SENT if out else MailFolderRole.INBOX,
        direction=MailDirection.OUT if out else MailDirection.IN,
        message_id=f"<{n}@x>",
        thread_id="t",
        subject="견적",
        sender=Address(f"p{n}@x.example", ""),
        to=(),
        cc=(),
        sent_at=fetched,
        in_reply_to="",
        references=(),
        size=1,
        attachments=(),
        fetched_at=fetched,
    )


def record(status: str, method: str = "", note: str = "", at: datetime = NOW) -> ThreadHandling:
    return ThreadHandling.record("t", status=status, method=method, note=note, now=at)


def test_완료는_처리_방법과_메모를_남긴다() -> None:
    h = record(" done ", "portal_reply", "  포털로 회신  ")

    assert (h.status, h.method, h.note) == (
        HandlingStatus.DONE,
        ResolutionMethod.PORTAL_REPLY,
        "포털로 회신",
    )
    assert h.audit_fields() == {"status": "done", "method": "portal_reply", "note": "포털로 회신"}
    assert (h.status.label, h.method and h.method.label) == ("완료", "포털 회신")


def test_완료가_아니면_처리_방법은_버린다() -> None:
    h = record("reviewing", "mail_reply", "담당자 확인 중")

    assert (h.method, h.note) == (None, "담당자 확인 중")


@pytest.mark.parametrize(
    ("status", "method", "note", "field"),
    [
        ("", "", "", "status"),
        ("finished", "", "", "status"),
        ("done", "", "", "method"),
        ("done", "fax", "", "method"),
        ("done", "other", "  ", "note"),  # 기타는 메모가 있어야
        ("waiting", "", "가" * (NOTE_MAX + 1), "note"),
    ],
)
def test_잘못된_입력(status: str, method: str, note: str, field: str) -> None:
    with pytest.raises(InvalidInputError) as exc:
        record(status, method, note)

    assert field in exc.value.errors


def test_기록이_없으면_마지막_메일로_판정() -> None:
    assert effective_status(None, [mail(1)]) is HandlingStatus.WAITING
    assert effective_status(None, [mail(1), mail(2, out=True)]) is None
    assert effective_status(None, []) is None


def test_기록이_자동_판정보다_우선() -> None:
    mails = [mail(1)]

    assert effective_status(record("reviewing"), mails) is HandlingStatus.REVIEWING
    assert effective_status(record("done", "no_action"), mails) is HandlingStatus.DONE


def test_완료_뒤_새로_받은_메일이면_다시_응답_대기() -> None:
    done = record("done", "mail_reply", at=NOW)
    later = NOW + timedelta(minutes=5)

    assert not reopened(done, [mail(1)])
    assert not reopened(done, [mail(1), mail(2, out=True, fetched=later)])  # 내 답장은 아님
    assert reopened(done, [mail(1), mail(2, fetched=later)])
    assert effective_status(done, [mail(1), mail(2, fetched=later)]) is HandlingStatus.WAITING
    assert not reopened(record("reviewing", at=NOW), [mail(2, fetched=later)])  # 완료만
