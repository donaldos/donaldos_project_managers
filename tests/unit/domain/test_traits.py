"""프로젝트 특성 — 값 정규화·검증, 2단계 분류에서 쓸 일치 규칙."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.domain.traits import (
    ProjectTrait,
    ProjectTraits,
    TraitKind,
    domain_hits,
    folder_hits,
    keyword_hits,
    parse_kind,
    parse_values,
    subject_hits,
)

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def errors_of(kind: TraitKind, raw: str) -> dict[str, str]:
    with pytest.raises(InvalidInputError) as exc:
        parse_values(kind, raw)
    return dict(exc.value.errors)


# ------------------------------------------------------------------ 입력


def test_쉼표로_여러_값_중복은_대소문자_무시로_하나() -> None:
    assert parse_values(TraitKind.KEYWORD, " 콜봇 , AICC,aicc ,  AI  상담사 ") == [
        "콜봇",
        "AICC",
        "AI 상담사",
    ]


def test_도메인은_정규화된다() -> None:
    assert parse_values(TraitKind.DOMAIN, "KWater.or.kr, hs.kim@songam.co.kr") == [
        "kwater.or.kr",
        "songam.co.kr",
    ]
    assert "형식" in errors_of(TraitKind.DOMAIN, "없는도메인")["value"]


def test_제목_패턴은_쉼표를_나누지_않고_정규식을_검사한다() -> None:
    assert parse_values(TraitKind.SUBJECT, r"\[ABC\]|ABC-\d{1,3}") == [r"\[ABC\]|ABC-\d{1,3}"]
    assert "정규식 오류" in errors_of(TraitKind.SUBJECT, "[ABC")["value"]
    assert "빈 제목" in errors_of(TraitKind.SUBJECT, "a*")["value"]


def test_폴더는_역슬래시를_슬래시로_앞뒤_슬래시는_뺀다() -> None:
    assert parse_values(TraitKind.FOLDER, "\\INBOX\\고객A\\") == ["INBOX/고객A"]


@pytest.mark.parametrize("raw", ["", " , ", "가", "x" * 201])
def test_잘못된_키워드(raw: str) -> None:
    assert errors_of(TraitKind.KEYWORD, raw)["value"]


def test_모르는_종류() -> None:
    with pytest.raises(InvalidInputError) as exc:
        parse_kind("weight")
    assert "kind" in exc.value.errors


# ------------------------------------------------------------------ 일치 규칙


@pytest.mark.parametrize(
    ("keyword", "text", "hit"),
    [
        ("LIG", "LIG 넥스원 회의", True),
        ("LIG", "in the daylight", False),  # 영문 단어 안에서는 안 걸린다
        ("lig", "[LIG]협의", True),
        ("V60", "V600 모델", False),
        ("세라젬", "세라젬에서 회신", True),  # 한글은 붙어 있어도 걸린다
        ("AI상담사", "ai상담사 도입", True),
        ("D&A", "LIG D&A 미팅", True),
        ("google speech", "Google Speech API", True),
    ],
)
def test_키워드_일치(keyword: str, text: str, hit: bool) -> None:
    assert keyword_hits(keyword, text) is hit


@pytest.mark.parametrize(
    ("address", "hit"),
    [
        ("kim@kwater.or.kr", True),
        ("Kim@Mail.KWater.or.kr", True),
        ("kim@notkwater.or.kr", False),
        ("kwater.or.kr", True),
    ],
)
def test_도메인_일치(address: str, hit: bool) -> None:
    assert domain_hits("kwater.or.kr", address) is hit


def test_예전에_www_를_붙여_저장한_도메인도_맞는다() -> None:
    assert domain_hits("www.his21.co.kr", "lee@his21.co.kr") is True
    assert domain_hits("www.his21.co.kr", "lee@nothis21.co.kr") is False


def test_제목_패턴_일치() -> None:
    assert subject_hits(r"\[abc\]", "RE: [ABC] 일정")
    assert not subject_hits(r"\[abc\]", "ABC 일정")
    assert not subject_hits("[", "아무 제목")  # 깨진 패턴은 일치하지 않음


def test_폴더_일치() -> None:
    assert folder_hits("INBOX/고객A", "inbox/고객A")
    assert folder_hits("INBOX/고객A", "INBOX\\고객A\\2026")
    assert not folder_hits("INBOX/고객A", "INBOX/고객AB")


# ------------------------------------------------------------------ 엔티티


def test_이력_필드는_종류별_목록() -> None:
    traits = ProjectTraits(
        project_id="p",
        items=(
            ProjectTrait(project_id="p", kind=TraitKind.KEYWORD, value="콜봇", added_at=NOW),
            ProjectTrait(project_id="p", kind=TraitKind.KEYWORD, value="AICC", added_at=NOW),
            ProjectTrait(project_id="p", kind=TraitKind.DOMAIN, value="a.com", added_at=NOW),
        ),
    )
    assert traits.id == "p"
    assert traits.has(TraitKind.KEYWORD, "aicc")
    assert traits.audit_fields() == {
        "domain": ["a.com"],
        "keyword": ["콜봇", "AICC"],
        "subject": [],
        "exclude": [],
        "folder": [],
    }
