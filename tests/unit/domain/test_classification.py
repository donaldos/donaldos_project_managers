"""규칙 분류 (ADR 0010) — 기존 시스템 동작(점수·판정·종류·스레드 전파)을 먼저 적은 테스트."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from dpm.domain.classification import (
    MailCategory,
    ProjectRules,
    RuleSet,
    ThreadAssignment,
    Verdict,
    Weights,
    classify_mail,
    classify_thread,
    decide,
    score_mail,
)
from dpm.domain.mail import Address, Attachment, MailFolderRole
from dpm.domain.mail_store import Mail, MailDirection

T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
ME = "me@us.example"

STT = ProjectRules(
    "stt",
    subject_patterns=(r"\[STT\]",),
    keywords=("음성인식", "LIG"),
    excludes=("뉴스레터",),
    domains=("kwater.or.kr",),
    participants=("kim@kwater.or.kr",),
    folders=("Inbox/K-water",),
)
CRM = ProjectRules("crm", keywords=("CRM",), domains=("acme.com",))
RULES = RuleSet((STT, CRM), Weights(), frozenset({ME}), frozenset({"us.example", "partner.com"}))


def mail(
    n: int = 1,
    *,
    subject: str = "",
    sender: str = "someone@else.example",
    to: tuple[str, ...] = (ME,),
    cc: tuple[str, ...] = (),
    out: bool = False,
    ref: str = "",
    files: tuple[str, ...] = (),
) -> Mail:
    at = T0 + timedelta(hours=n)
    return Mail(
        id=f"m{n}",
        account="회사",
        source_ref=ref or f"Inbox/{n}.eml",
        folder=MailFolderRole.SENT if out else MailFolderRole.INBOX,
        direction=MailDirection.OUT if out else MailDirection.IN,
        message_id=f"<{n}@x>",
        thread_id="t",
        subject=subject,
        sender=Address(sender, ""),
        to=tuple(Address(a, "") for a in to),
        cc=tuple(Address(a, "") for a in cc),
        sent_at=at,
        in_reply_to="",
        references=(),
        size=1,
        attachments=tuple(Attachment(f, "a/b", 1, inline=False) for f in files),
        fetched_at=at,
    )


def scores(m: Mail) -> dict[str, float]:
    return {c.project_id: c.score for c in score_mail(m, RULES)}


# ------------------------------------------------------------------ 점수


@pytest.mark.parametrize(
    ("m", "expected"),
    [
        (mail(subject="[STT] 회의"), {"stt": 3}),  # 제목 패턴
        (mail(subject="음성인식 회의"), {"stt": 2}),  # 제목 키워드
        (mail(subject="회의", files=("음성인식_결과.xlsx",)), {"stt": 0.5}),  # 첨부 이름
        (mail(subject="daylight saving"), {}),  # 'LIG' 는 영문 단어 안에서 안 걸림
        (mail(subject="LIG협의"), {"stt": 2}),  # 한글은 붙어도 걸림
        (mail(sender="a@mail.kwater.or.kr"), {"stt": 3}),  # 하위 도메인
        (mail(sender="kim@kwater.or.kr"), {"stt": 4}),  # 도메인 + 참여자
        (
            mail(cc=("kim@kwater.or.kr",)),
            {"stt": 1},
        ),  # 참조의 참여자 (받은 메일 도메인은 보낸 사람만)
        (mail(ref="Inbox/K-water/2026/a.eml"), {"stt": 3}),  # 관련 폴더(하위 포함)
        (mail(subject="[STT] 뉴스레터"), {"stt": 1}),  # 제외어 -2
        (mail(subject="음성인식 뉴스레터"), {}),  # 0 이하면 후보에서 뺀다
    ],
)
def test_신호별_점수(m: Mail, expected: dict[str, float]) -> None:
    assert scores(m) == expected


def test_보낸_메일은_받는_사람_도메인으로() -> None:
    sent = mail(sender=ME, to=("x@kwater.or.kr",), cc=("y@acme.com",), out=True)

    assert scores(sent) == {"stt": 3, "crm": 3}


def test_근거와_높은_순() -> None:
    [first, second] = score_mail(mail(subject="[STT] CRM 연동", sender="kim@kwater.or.kr"), RULES)

    assert (first.project_id, first.score, second.project_id, second.score) == (
        "stt",
        7.0,
        "crm",
        2.0,
    )
    assert first.reasons == (
        r"제목 패턴 /\[STT\]/ +3",
        "도메인 kwater.or.kr +3",
        "참여자 kim@kwater.or.kr +1",
    )


def test_내_주소는_참여자로_세지_않는다() -> None:
    rules = replace(RULES, projects=(ProjectRules("p", participants=(ME,)),))

    assert score_mail(mail(), rules) == []


# ------------------------------------------------------------------ 판정


@pytest.mark.parametrize(
    ("top", "second", "expected"),
    [
        (3.0, 0.0, Verdict.RULE),  # 최소 점수 딱
        (2.5, 0.0, Verdict.AMBIGUOUS),  # 최소 점수 미만
        (4.5, 3.0, Verdict.RULE),  # 차이 1.5 딱
        (4.4, 3.0, Verdict.AMBIGUOUS),  # 차이 부족
    ],
)
def test_판정(top: float, second: float, expected: Verdict) -> None:
    from dpm.domain.classification import Candidate

    candidates = [Candidate("a", top)] + ([Candidate("b", second)] if second else [])

    assert decide(candidates, Weights())[1] is expected


def test_후보가_없으면_none() -> None:
    assert decide([], Weights()) == (None, Verdict.NONE)


def test_가중치는_설정값을_쓴다() -> None:
    rules = replace(RULES, weights=Weights(keyword_subject=5))

    assert classify_mail(mail(subject="음성인식"), rules).project_id == "stt"
    assert classify_mail(mail(subject="음성인식"), RULES).verdict is Verdict.AMBIGUOUS


# ------------------------------------------------------------------ 종류


@pytest.mark.parametrize(
    ("m", "category"),
    [
        (mail(sender=ME, to=(ME,)), MailCategory.NOTE),  # 나 → 나
        (mail(sender=ME, to=(ME, "x@us.example")), MailCategory.WORK),  # 동료가 있으면 업무
        (mail(subject="(광고) 연말 할인"), MailCategory.AD),
        (mail(subject="[광고] 세미나"), MailCategory.AD),
        (mail(sender="x@partner.com"), MailCategory.WORK),  # 등록된 조직 도메인
        (mail(sender="x@team.us.example"), MailCategory.WORK),  # 내 도메인의 하위
        (mail(sender="news@shop.example"), MailCategory.OTHER),  # 받는 사람이 나뿐이면 기타
        (mail(subject="[STT] 회의", sender="news@shop.example"), MailCategory.WORK),  # 분류됨
    ],
)
def test_메일_종류(m: Mail, category: MailCategory) -> None:
    assert classify_mail(m, RULES).category is category


def test_광고는_프로젝트를_붙이지_않는다() -> None:
    result = classify_mail(mail(subject="(광고) [STT] 특가"), RULES)

    assert (result.category, result.project_id, result.verdict) == (
        MailCategory.AD,
        None,
        Verdict.NONE,
    )
    assert result.candidates  # 근거는 남긴다


# ------------------------------------------------------------------ 스레드


def test_스레드_전파() -> None:
    mails = [
        mail(1, subject="[STT] 회의 일정"),
        mail(2, subject="Re: 회의 일정", sender="x@partner.com"),  # 업무, 후보 없음
        mail(3, subject="Re: 회의 일정", sender="news@shop.example"),  # 기타 → 전파되면 업무
        mail(4, subject="(광고) 끼어든 광고"),
    ]

    thread, results = classify_thread("t", mails, RULES)

    assert (thread.category, thread.project_id, thread.verdict) == (
        MailCategory.WORK,
        "stt",
        Verdict.RULE,
    )
    assert [(r.project_id, r.verdict, r.category) for r in results] == [
        ("stt", Verdict.RULE, MailCategory.WORK),
        ("stt", Verdict.THREAD, MailCategory.WORK),
        ("stt", Verdict.THREAD, MailCategory.WORK),
        (None, Verdict.NONE, MailCategory.AD),
    ]


def test_스레드_표는_많이_받은_프로젝트() -> None:
    mails = [
        mail(1, subject="CRM 연동", sender="a@acme.com"),  # crm 5
        mail(2, subject="[STT] 연동"),  # stt 3
        mail(3, subject="CRM 일정", sender="a@acme.com"),  # crm 5
    ]

    thread, results = classify_thread("t", mails, RULES)

    assert thread.project_id == "crm"
    assert [r.project_id for r in results] == ["crm", "stt", "crm"]  # 자기 결과는 그대로


def test_저신뢰만_있으면_미분류() -> None:
    thread, _ = classify_thread("t", [mail(subject="음성인식", sender="x@partner.com")], RULES)

    assert (thread.verdict, thread.unclassified) == (Verdict.AMBIGUOUS, True)


def test_수동_지정이_이긴다() -> None:
    mails = [mail(1, subject="[STT] 회의"), mail(2, sender="news@shop.example")]

    thread, results = classify_thread(
        "t", mails, RULES, assignment=ThreadAssignment("t", "crm", T0)
    )

    assert (thread.category, thread.project_id, thread.verdict) == (
        MailCategory.WORK,
        "crm",
        Verdict.MANUAL,
    )
    assert [(r.project_id, r.verdict) for r in results] == [
        ("stt", Verdict.RULE),  # 메일 단위 근거는 규칙 그대로
        ("crm", Verdict.THREAD),  # 프로젝트 없던 메일은 지정을 따른다
    ]


def test_업무_아님_지정은_미분류에서_뺀다() -> None:
    mails = [mail(subject="음성인식", sender="x@partner.com")]  # 원래 저신뢰·미분류

    thread, results = classify_thread("t", mails, RULES, assignment=ThreadAssignment("t", None, T0))

    assert (thread.category, thread.project_id, thread.verdict, thread.unclassified) == (
        MailCategory.OTHER,
        None,
        Verdict.MANUAL,
        False,
    )
    assert results[0].verdict is Verdict.AMBIGUOUS


def test_기타만_있으면_기타_스레드() -> None:
    thread, _ = classify_thread("t", [mail(sender="news@shop.example")], RULES)

    assert (thread.category, thread.project_id, thread.unclassified) == (
        MailCategory.OTHER,
        None,
        False,
    )


# ------------------------------------------------------------------ 지문


def test_규칙이_바뀌면_지문이_바뀐다() -> None:
    same = RuleSet((CRM, STT), Weights(), frozenset({ME}), frozenset({"partner.com", "us.example"}))

    assert RULES.fingerprint() == same.fingerprint()  # 프로젝트 순서는 상관없음
    assert RULES.fingerprint() != replace(RULES, weights=Weights(min_score=4)).fingerprint()
    assert RULES.fingerprint() != replace(RULES, projects=(STT,)).fingerprint()
    assert RULES.fingerprint() != replace(RULES, my_addresses=frozenset()).fingerprint()
