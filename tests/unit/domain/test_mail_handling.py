"""메일 처리 기록 (ADR 0013) — 입력 검증, 메일별 상태, 스레드 상태."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.domain.mail import Address, MailFolderRole
from dpm.domain.mail_handling import (
    NOTE_MAX,
    HandlingStatus,
    MailHandling,
    ResolutionMethod,
    mail_statuses,
    thread_status,
)
from dpm.domain.mail_store import Mail, MailDirection

NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)
W, R, D = HandlingStatus.WAITING, HandlingStatus.REVIEWING, HandlingStatus.DONE


def mail(n: int, *, out: bool = False) -> Mail:
    at = NOW + timedelta(minutes=n)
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
        sent_at=at,
        in_reply_to="",
        references=(),
        size=1,
        attachments=(),
        fetched_at=at,
    )


def record(status: str, method: str = "", note: str = "", mail_id: str = "m1") -> MailHandling:
    return MailHandling.record(mail_id, status=status, method=method, note=note, now=NOW)


def test_완료는_처리_방법과_메모를_남긴다() -> None:
    h = record(" done ", "portal_reply", "  포털로 회신  ")

    assert (h.id, h.status, h.method, h.note) == (
        "m1",
        D,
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


def test_기록이_없으면_뒤에_내가_답했는지로_판정() -> None:
    mails = [mail(1), mail(2), mail(3, out=True), mail(4)]

    assert mail_statuses(mails, {}) == {"m1": None, "m2": None, "m3": None, "m4": W}


def test_기록이_우선이고_메일마다_따로() -> None:
    mails = [mail(1), mail(2), mail(3, out=True), mail(4), mail(5)]
    handling = {
        "m1": record("reviewing", mail_id="m1"),  # 답했어도 기록이 이긴다
        "m4": record("done", "portal_reply", mail_id="m4"),
    }

    assert mail_statuses(mails, handling) == {"m1": R, "m2": None, "m3": None, "m4": D, "m5": W}


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ({"a": D, "b": R, "c": W}, W),  # 하나라도 대기면 대기
        ({"a": D, "b": R, "c": None}, R),
        ({"a": D, "b": None}, D),
        ({"a": None, "b": None}, None),
        ({}, None),
    ],
)
def test_스레드_상태는_메일_상태를_모은다(
    statuses: dict[str, HandlingStatus | None], expected: HandlingStatus | None
) -> None:
    assert thread_status(statuses) is expected
