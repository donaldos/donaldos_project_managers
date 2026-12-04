"""메일 스레드 규칙·방향·중복 열쇠 (순수 로직)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from dpm.domain.mail import Address, MailFolderRole, RawMail
from dpm.domain.mail_store import (
    NO_ID_PREFIX,
    MailDirection,
    MailThread,
    direction_of,
    message_key,
)
from dpm.domain.threading import is_reply_or_forward, parent_ids, subject_key
from tests.fakes.clock import DEFAULT_NOW


@pytest.mark.parametrize(
    ("subject", "key", "reply"),
    [
        ("프로젝트 회의", "프로젝트 회의", False),
        ("Re: 프로젝트 회의", "프로젝트 회의", True),
        ("RE: Fwd:  프로젝트   회의 ", "프로젝트 회의", True),
        ("회신: 전달: 견적", "견적", True),
        ("Re[2]: Status", "status", True),
        ("RE\N{FULLWIDTH COLON} 견적", "견적", True),  # 전각 콜론
        ("Report: 결과", "report: 결과", False),  # 're' 로 시작하는 단어는 표시가 아님
        ("", "", False),
    ],
)
def test_제목_열쇠와_답장_표시(subject: str, key: str, reply: bool) -> None:
    assert subject_key(subject) == key
    assert is_reply_or_forward(subject) is reply


def test_원글_후보는_In_Reply_To_다음_References_가까운_것부터() -> None:
    assert parent_ids("c", ("a", "b", "c")) == ["c", "b", "a"]
    assert parent_ids("", ()) == []


def raw(**kw: object) -> RawMail:
    base: dict[str, object] = {
        "ref": "Inbox/x.eml",
        "folder": MailFolderRole.INBOX,
        "message_id": "m@x",
        "subject": "s",
        "sender": Address("kim@client.example"),
    }
    return RawMail(**(base | kw))  # type: ignore[arg-type]


def test_방향은_보낸편지함이거나_보낸_사람이_나면_보냄() -> None:
    mine = {"me@us.example"}

    assert direction_of(raw(), mine) is MailDirection.IN
    assert direction_of(raw(folder=MailFolderRole.SENT), mine) is MailDirection.OUT
    assert direction_of(raw(sender=Address("me@us.example")), mine) is MailDirection.OUT
    assert direction_of(raw(sender=None), mine) is MailDirection.IN


def test_Message_ID_가_없으면_계정과_위치로_만든_고정_열쇠() -> None:
    no_id = raw(message_id="")

    assert message_key(raw(), "회사") == "m@x"
    assert message_key(no_id, "회사") == message_key(no_id, "회사")
    assert message_key(no_id, "회사").startswith(NO_ID_PREFIX)
    assert message_key(no_id, "회사") != message_key(raw(message_id="", ref="b"), "회사")


def test_스레드에_메일을_더하면_기간과_수가_늘어난다() -> None:
    t = MailThread(id="t", subject_key="k", first_at=DEFAULT_NOW, last_at=DEFAULT_NOW)

    older = t.with_mail(DEFAULT_NOW - timedelta(days=1)).with_mail(DEFAULT_NOW + timedelta(hours=1))

    assert older.first_at == DEFAULT_NOW - timedelta(days=1)
    assert older.last_at == DEFAULT_NOW + timedelta(hours=1)
    assert older.mail_count == 3
