"""eml 헤더 읽기 — 한글 인코딩·접힌 줄·깨진 값."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest

from dpm.adapters.mail import headers
from dpm.domain.mail import Address
from tests.fakes.eml import b_word, eml_bytes


def parse(data: bytes):  # type: ignore[no-untyped-def]
    return headers.parse_head(headers.read_head(io.BytesIO(data)))


@pytest.mark.parametrize(
    ("encoded", "expected"),
    [
        (b_word("프로젝트 회의"), "프로젝트 회의"),
        (b_word("견적 요청", "ks_c_5601-1987"), "견적 요청"),  # Outlook 한국어
        (b_word("똠방각하", "euc-kr"), "똠방각하"),  # EUC-KR 밖 글자 → CP949 로
        ("Re: " + b_word("회의록") + " " + b_word(" 공유"), "Re: 회의록 공유"),
        ("=?utf-8?Q?=ED=95=9C=EA=B8=80?=", "한글"),
        ("plain subject", "plain subject"),
        ("=?x-unknown?B?7ZWc6riA?=", "한글"),  # 모르는 문자셋 → UTF-8 로 시도
        ("=?UTF-8?B?%%%?=", "=?UTF-8?B?%%%?="),  # 깨진 인코딩은 원래 글자
    ],
)
def test_제목_디코딩(encoded: str, expected: str) -> None:
    msg = parse(eml_bytes(subject=encoded))

    assert headers.decode_words(headers.raw(msg, "Subject")) == expected


def test_인코딩_없이_날바이트로_온_한글_헤더() -> None:
    cp949 = eml_bytes(subject="").replace(b"Subject: ", b"Subject: " + "결재 요청".encode("cp949"))
    utf8 = eml_bytes(subject="").replace(b"Subject: ", b"Subject: " + "결재 요청".encode())

    for data in (cp949, utf8):
        assert headers.decode_words(headers.raw(parse(data), "Subject")) == "결재 요청"


def test_접힌_제목은_한_줄로() -> None:
    folded = b_word("아주 긴 제목의") + "\r\n " + b_word(" 다음 줄")
    msg = parse(eml_bytes(subject=folded))

    assert headers.decode_words(headers.raw(msg, "Subject")) == "아주 긴 제목의 다음 줄"


def test_주소_목록_이름의_쉼표와_한글() -> None:
    to = ", ".join(
        [
            f'"{b_word("김, 부장")}" <Kim@Client.Example>',
            f"{b_word('이대리')} <lee@x.example>",
            "bare@y.example",
        ]
    )
    msg = parse(eml_bytes(to=to))

    assert headers.addresses(msg, "To") == (
        Address("kim@client.example", "김, 부장"),
        Address("lee@x.example", "이대리"),
        Address("bare@y.example", ""),
    )
    assert headers.addresses(msg, "Cc") == ()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Thu, 03 Dec 2026 10:00:00 +0900", datetime(2026, 12, 3, 1, 0, tzinfo=UTC)),
        ("Thu, 03 Dec 2026 10:00:00 -0000", datetime(2026, 12, 3, 10, 0, tzinfo=UTC)),
        ("엉망인 날짜", None),
        ("", None),
    ],
)
def test_날짜는_UTC(value: str, expected: datetime | None) -> None:
    assert headers.date_utc(parse(eml_bytes(date=value))) == expected


def test_ID_꺾쇠_제거와_References_목록() -> None:
    extra = b"In-Reply-To: <a@x>\r\nReferences: <r1@x>\r\n <r2@x> <a@x>"
    msg = parse(eml_bytes(message_id="no-brackets@x", extra=extra))

    assert headers.one_id(msg, "Message-ID") == "no-brackets@x"
    assert headers.one_id(msg, "In-Reply-To") == "a@x"
    assert headers.many_ids(msg, "References") == ("r1@x", "r2@x", "a@x")
    assert headers.one_id(msg, "X-None") == ""


def test_헤더_끝까지만_읽는다() -> None:
    body = b"X" * 500_000
    fp = io.BytesIO(eml_bytes(body=body))

    head = headers.read_head(fp)

    assert head.endswith(b"Message-ID: <m1@client.example>")
    assert fp.tell() < 100_000  # 본문을 끝까지 읽지 않음


def test_헤더가_너무_길면_한도까지만() -> None:
    head = headers.read_head(io.BytesIO(b"X-Long: " + b"a" * 2000), max_bytes=100)

    assert len(head) == 100
