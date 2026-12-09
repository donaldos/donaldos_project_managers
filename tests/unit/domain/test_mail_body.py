"""본문 나누기 — 인용된 이전 메일과 긴 본문의 나머지를 접을 수 있게 가른다."""

from __future__ import annotations

import pytest

from dpm.domain.mail_body import HEAD_CHARS, HEAD_LINES, BodyParts, split_body
from dpm.domain.mail_query import MailBody


def lines(n: int, word: str = "줄") -> str:
    return "\n".join(f"{word} {i}" for i in range(1, n + 1))


def test_짧은_본문은_그대로() -> None:
    assert split_body("안녕하세요.\n확인 부탁드립니다.") == BodyParts(
        head="안녕하세요.\n확인 부탁드립니다."
    )


@pytest.mark.parametrize(
    "marker",
    [
        "-----Original Message-----",
        "----- Original Message -----",
        "-----원본 메시지-----",
        "--------- 원본 메일 ---------",
        "On Thu, Dec 3, 2026 at 10:00 AM Kim <kim@client.example> wrote:",
        "2026년 12월 3일 (목) 오전 10:00, 김과장 <kim@client.example>님이 작성:",
    ],
)
def test_구분선·작성자_줄부터_인용(marker: str) -> None:
    text = f"네 확인했습니다.\n\n{marker}\n지난 메일 내용"

    parts = split_body(text)

    assert parts.head == "네 확인했습니다."
    assert parts.quoted == f"{marker}\n지난 메일 내용"
    assert parts.quoted_lines == 2


@pytest.mark.parametrize(
    "header",
    [
        "From: Kim <kim@client.example>\nSent: Thursday, December 3, 2026 10:00 AM\n"
        "To: me@us.example\nSubject: 견적 문의",
        "보낸 사람: 김과장 <kim@client.example>\n보낸 날짜: 2026-12-03 10:00\n"
        "받는 사람: 나\n제목: 견적 문의",
        "**From:** Kim\n**Date:** 2026-12-03\n**Subject:** 견적 문의",
    ],
)
def test_머리글_묶음부터_인용(header: str) -> None:
    parts = split_body(f"회신드립니다.\n\n{header}\n\n지난 본문")

    assert parts.head == "회신드립니다."
    assert parts.quoted.startswith(header.split("\n")[0])
    assert parts.quoted.endswith("지난 본문")


def test_From_줄만_있으면_인용이_아님() -> None:
    text = "From: 담당자 명단 아래 참고\n- 홍길동\n- 김철수"

    assert split_body(text).quoted == ""


def test_끝의_꺾쇠_줄_묶음은_인용() -> None:
    text = "좋습니다.\n\n> 일정 가능하실까요?\n>\n> 감사합니다."

    parts = split_body(text)

    assert parts.head == "좋습니다."
    assert parts.quoted == "> 일정 가능하실까요?\n>\n> 감사합니다."


def test_중간에_한_줄만_꺾쇠면_인용이_아님() -> None:
    text = "말씀하신\n> 이 부분\n에 대해 답합니다."

    assert split_body(text).quoted == ""


def test_전달은_인용으로_보지_않음() -> None:
    text = "참고하세요.\n\n---------- Forwarded message ---------\nFrom: Kim\n내용"

    assert split_body(text).quoted == ""


def test_인용_위에_글이_없으면_나누지_않음() -> None:
    text = "-----Original Message-----\nFrom: Kim\nSent: today\nSubject: x\n본문"

    parts = split_body(text)

    assert parts.quoted == ""
    assert parts.head.startswith("-----Original Message-----")


def test_긴_본문은_앞부분만_먼저() -> None:
    parts = split_body(lines(HEAD_LINES + 10))

    assert parts.head == lines(HEAD_LINES)
    assert parts.rest.startswith(f"줄 {HEAD_LINES + 1}")
    assert parts.rest_lines == 10


def test_나머지가_조금뿐이면_접지_않음() -> None:
    parts = split_body(lines(HEAD_LINES + 2))

    assert parts.rest == ""
    assert parts.head == lines(HEAD_LINES + 2)


def test_글자_수로도_자름() -> None:
    long_line = "가" * 400
    text = "\n".join([long_line] * 10)

    parts = split_body(text)

    assert len(parts.head) <= HEAD_CHARS
    assert parts.head.count("\n") + 1 == HEAD_CHARS // 401
    assert parts.rest


def test_아주_긴_첫_줄도_한_줄은_보임() -> None:
    text = "가" * (HEAD_CHARS * 2) + "\n" + lines(10)

    parts = split_body(text)

    assert parts.head == "가" * (HEAD_CHARS * 2)
    assert parts.rest_lines == 10


def test_긴_본문과_인용을_함께() -> None:
    text = lines(HEAD_LINES + 10) + "\n\n-----Original Message-----\n이전"

    parts = split_body(text)

    assert parts.rest_lines == 10
    assert parts.quoted == "-----Original Message-----\n이전"


def test_MailBody_에서_바로_쓴다() -> None:
    assert MailBody("본문\n> a\n> b").parts == BodyParts(head="본문", quoted="> a\n> b")
