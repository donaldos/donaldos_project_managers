"""IMAP 응답 해석 (ADR 0011) — 서버 없이 실제 응답 모양의 바이트로 확인한다."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dpm.adapters.mail.imap_proto import (
    NO_NAME,
    bodystructure_attachments,
    imap_date,
    parse_fetch,
    parse_list,
    parse_sexp,
    quote,
    utf7_decode,
    utf7_encode,
)


@pytest.mark.parametrize(
    ("name", "encoded"),
    [
        ("INBOX", "INBOX"),
        ("페르소나에이아이", "&05i5dMGMsJjF0Md0xUTHdA-"),
        ("[Gmail]/보낸편지함", "[Gmail]/&vPSwuNO4ycDVaA-"),
        ("R&D", "R&-D"),
        ("업무/A사", "&xcW7NA-/A&wKw-"),
    ],
)
def test_폴더_이름은_수정_UTF7_로_오간다(name: str, encoded: str) -> None:
    assert utf7_encode(name) == encoded
    assert utf7_decode(encoded) == name


def test_따옴표와_날짜() -> None:
    assert quote('a "b" \\c') == '"a \\"b\\" \\\\c"'
    assert imap_date(datetime(2026, 3, 1, tzinfo=UTC)) == "01-Mar-2026"


def test_응답_문법을_중첩_목록으로() -> None:
    data = b'(\\HasNoChildren) "/" "a b" NIL {3}\r\nx y (1 (2)) BODY[HEADER.FIELDS (A B)]'

    assert parse_sexp(data) == [
        [b"\\HasNoChildren"],
        b"/",
        b"a b",
        None,
        b"x y",
        [b"1", [b"2"]],
        b"BODY[HEADER.FIELDS (A B)]",
    ]


def test_LIST_응답() -> None:
    data = [
        b'(\\HasNoChildren) "/" "INBOX"',
        b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
        b'(\\HasNoChildren \\Sent) "/" "[Gmail]/&vPSwuNO4ycDVaA-"',
        (b'(\\HasNoChildren) "/" {24}', b"&05i5dMGMsJjF0Md0xUTHdA-"),
        None,
    ]

    found = parse_list(data)

    assert [name for _, name in found] == [
        "INBOX",
        "[Gmail]",
        "[Gmail]/보낸편지함",
        "페르소나에이아이",
    ]
    assert "\\NOSELECT" in found[1][0]
    assert "\\SENT" in found[2][0]


def test_FETCH_응답은_UID_별로_묶는다() -> None:
    head = b"Subject: hi\r\n\r\n"
    data = [
        (b"1 (UID 7 RFC822.SIZE 120 X-GM-THRID 1789 BODY[HEADER] {%d}" % len(head), head),
        b")",
        (b"2 (UID 9 BODY[HEADER] {%d}" % len(head), head),
        b" RFC822.SIZE 50)",
    ]

    got = parse_fetch(data)

    assert sorted(got) == [7, 9]
    assert got[7]["BODY[HEADER]"] == head
    assert got[7]["X-GM-THRID"] == b"1789"
    assert got[9]["RFC822.SIZE"] == b"50"


def bs(data: bytes) -> object:
    return parse_sexp(data)[0]


def test_BODYSTRUCTURE_에서_첨부만_고른다() -> None:
    structure = bs(
        b'(("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 10 1 NIL NIL NIL NIL)'
        b'("text" "html" ("charset" "utf-8") NIL NIL "quoted-printable" 20 1 NIL NIL NIL NIL)'
        b' "alternative")'
    )
    attachment = bs(
        b'("application" "pdf" ("name" "=?UTF-8?B?6rCV7J2Y?=.pdf") NIL NIL "base64" 400'
        b' NIL ("attachment" ("filename" "=?UTF-8?B?6rCV7J2Y?=.pdf")) NIL NIL)'
    )
    inline = bs(
        b'("image" "png" ("name" "sig.png") "<sig>" NIL "base64" 40 NIL ("inline" NIL) NIL NIL)'
    )
    mixed = [structure, attachment, inline, b"mixed"]

    found = bodystructure_attachments(mixed)

    assert [(a.filename, a.content_type, a.size, a.inline) for a in found] == [
        ("강의.pdf", "application/pdf", 300, False),
        ("sig.png", "image/png", 30, True),
    ]


@pytest.mark.parametrize(
    ("params", "name"),
    [
        (b'("filename*" "utf-8\'\'%EA%B0%95%EC%9D%98.pdf")', "강의.pdf"),
        (b'("filename*0*" "utf-8\'\'%EA%B0%95" "filename*1*" "%EC%9D%98.pdf")', "강의.pdf"),
        (b'("filename*" "ks_c_5601-1987\'\'%B0%AD%C0%C7.pdf")', "강의.pdf"),
        (b"NIL", NO_NAME),
    ],
)
def test_RFC2231_첨부_이름(params: bytes, name: str) -> None:
    part = bs(
        b'("application" "octet-stream" NIL NIL NIL "7bit" 10 NIL ("attachment" '
        + params
        + b") NIL NIL)"
    )

    assert [a.filename for a in bodystructure_attachments(part)] == [name]


def test_첨부된_메일_message_rfc822() -> None:
    envelope = b"(NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL)"
    inner = b'("text" "plain" NIL NIL NIL "7bit" 1 1)'
    part = bs(
        b'("message" "rfc822" ("name" "fw.eml") NIL NIL "7bit" 100 '
        + envelope
        + b" "
        + inner
        + b' 5 NIL ("attachment" ("filename" "fw.eml")) NIL NIL)'
    )

    assert [(a.filename, a.size) for a in bodystructure_attachments(part)] == [("fw.eml", 100)]
