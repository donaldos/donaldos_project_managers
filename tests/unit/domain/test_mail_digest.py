"""받은 메일 AI 정리 (ADR 0014) — 보낼 글 만들기·입력 해시·응답 검사·비용."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from dpm.domain.ai_usage import UNKNOWN_PRICE, AiUsage, cost_usd
from dpm.domain.mail import Address, Attachment, MailFolderRole
from dpm.domain.mail_digest import (
    BODY_MAX_CHARS,
    LIST_MAX,
    OUTPUT_SCHEMA,
    TEXT_MAX,
    DigestError,
    TodoOwner,
    build_input,
    digest_from_data,
    parse_digest,
)
from dpm.domain.mail_store import Mail, MailDirection

SEOUL = ZoneInfo("Asia/Seoul")
AT = datetime(2026, 12, 3, 1, 30, tzinfo=UTC)  # 서울 10:30 (목)


def a_mail(**over: object) -> Mail:
    fields: dict[str, object] = {
        "id": "m1",
        "account": "gmail",
        "source_ref": "INBOX/1",
        "folder": MailFolderRole.INBOX,
        "direction": MailDirection.IN,
        "message_id": "<1@x>",
        "thread_id": "t1",
        "subject": "견적 문의",
        "sender": Address("kim@client.example", "김과장"),
        "to": (Address("me@us.example", "나"),),
        "cc": (),
        "sent_at": AT,
        "in_reply_to": "",
        "references": (),
        "size": 100,
        "attachments": (
            Attachment("견적서.pdf"),
            Attachment("logo.png", inline=True),
        ),
        "fetched_at": AT,
    }
    fields.update(over)
    return Mail(**fields)  # type: ignore[arg-type]


def inp(body: str | None, **over: object):  # type: ignore[no-untyped-def]
    return build_input(a_mail(**over), body, me_name="나", me_emails=["me@us.example"], tz=SEOUL)


def test_메타데이터와_현지_날짜·요일() -> None:
    text = inp("본문").text

    assert "메일 날짜: 2026-12-03 (목) 10:30" in text
    assert "보낸 사람: 김과장 <kim@client.example>" in text
    assert "받는 사람: 나 <me@us.example>" in text
    assert "첨부: 견적서.pdf" in text and "logo.png" not in text  # 본문 그림은 뺀다
    assert "나: 나 (me@us.example)" in text


def test_본문을_보내지_않으면_메타데이터만() -> None:
    x = inp(None)

    assert x.used_body is False
    assert "(보내지 않음" in x.text


def test_본문과_인용을_나눠서_보낸다() -> None:
    x = inp("금요일까지 부탁드립니다.\n\n-----Original Message-----\n지난 메일")

    assert x.used_body is True
    head, quoted = x.text.split("[이전 메일 인용 — 참고용]")
    assert "금요일까지 부탁드립니다." in head and "지난 메일" not in head
    assert "지난 메일" in quoted


def test_긴_본문은_자른다() -> None:
    x = inp("가" * (BODY_MAX_CHARS + 500))

    assert "(이하 생략)" in x.text
    assert x.text.count("가") == BODY_MAX_CHARS


def test_입력_해시는_글·모델이_같을_때만_같다() -> None:
    a, b = inp("본문"), inp("본문")

    assert a.hash("m1") == b.hash("m1")
    assert a.hash("m1") != a.hash("m2")
    assert a.hash("m1") != inp("다른 본문").hash("m1")
    assert a.hash("m1") != inp(None).hash("m1")


def test_스키마는_모든_필드가_필수이고_추가_필드_없음() -> None:
    assert set(OUTPUT_SCHEMA["required"]) == set(OUTPUT_SCHEMA["properties"])
    assert OUTPUT_SCHEMA["additionalProperties"] is False


def parse(data: dict[str, object]):  # type: ignore[no-untyped-def]
    return parse_digest(data, mail_id="m1", model="mm", input_hash="h", used_body=True, now=AT)


def test_응답을_검사해_정리로() -> None:
    d = parse(
        {
            "headline": " 견적 수정 ",
            "summary": "요약",
            "requests": [
                {"who": "김과장", "what": "회신", "due": "2026-12-04"},
                {"who": "x", "what": "  ", "due": ""},  # 내용 없는 요청은 뺀다
            ],
            "responses": ["대응1", "", 3],
            "todos": [
                {"owner": "me", "text": "할 일", "due": "12월 4일"},  # 형식이 틀린 기한은 비운다
                {"owner": "boss", "text": "남", "due": "2026-02-30"},  # 모르는 owner·없는 날짜
            ],
            "cautions": "문자열",  # 목록이 아니면 무시
        }
    )

    assert d.headline == "견적 수정"
    assert [(r.who, r.what, r.due) for r in d.requests] == [("김과장", "회신", date(2026, 12, 4))]
    assert d.responses == ("대응1",)
    assert [(t.owner, t.due) for t in d.todos] == [(TodoOwner.ME, None), (TodoOwner.UNKNOWN, None)]
    assert d.cautions == ()
    assert (d.model, d.input_hash, d.used_body, d.created_at) == ("mm", "h", True, AT)


def test_길이와_개수를_제한한다() -> None:
    d = parse({"headline": "가" * (TEXT_MAX + 10), "summary": "", "cautions": ["c"] * 50})

    assert len(d.headline) == TEXT_MAX
    assert len(d.cautions) == LIST_MAX


def test_요약이_하나도_없으면_오류() -> None:
    with pytest.raises(DigestError):
        parse({"headline": "", "summary": " "})


def test_한_줄_요약이_없으면_요약_첫_줄로() -> None:
    assert parse({"summary": "첫 줄\n둘째 줄"}).headline == "첫 줄"


def test_저장한_JSON_에서_되살린다() -> None:
    d = parse({"headline": "h", "summary": "s", "todos": [{"owner": "other", "text": "t"}]})

    back = digest_from_data(
        d.to_data(),
        mail_id="m1",
        model="mm",
        prompt_version="0",
        input_hash="h",
        used_body=True,
        created_at=AT,
    )

    assert back.to_data() == d.to_data()
    assert back.prompt_version == "0"


def test_비용_계산() -> None:
    assert cost_usd("claude-sonnet-5-5", 1_000_000, 100_000) == pytest.approx(3.0)
    assert cost_usd("모르는-모델", 1_000_000, 0) == pytest.approx(UNKNOWN_PRICE[0])
    u = AiUsage.of(at=AT, feature="f", model="claude-haiku-5-5", input_tokens=0, output_tokens=0)
    assert u.cost_usd == 0
