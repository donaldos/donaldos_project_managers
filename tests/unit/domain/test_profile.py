"""내 프로필 domain — 초기값, 검증, 내 주소 판별."""

from __future__ import annotations

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.domain.profile import Profile, ProfileDraft
from tests.fakes.clock import DEFAULT_NOW as NOW


def test_설정_초기값은_잘못된_주소를_빼고_저장_전_상태() -> None:
    seed = Profile.seed("  홍  길동 ", ["Me@Company.com", "잘못", "me@company.com"])

    assert seed.name == "홍 길동"
    assert seed.emails == ("me@company.com",)
    assert not seed.saved


def test_내_주소_판별은_대소문자·꺾쇠_무시() -> None:
    me = Profile(name="나", emails=("me@company.com", "alias@company.com"))

    assert me.is_mine("<ME@Company.COM>")
    assert me.is_mine("alias@company.com")
    assert not me.is_mine("other@company.com")
    assert not me.is_mine("형식 아님")


def test_저장값_정리() -> None:
    draft = ProfileDraft(
        name=" 홍길동 ",
        emails="me@a.com, ME@a.com\nalias@a.com",
        signature="\n홍길동 드림   \r\n010-0000-0000  \n\n",
    )

    saved = draft.apply(Profile(), now=NOW)

    assert saved.name == "홍길동"
    assert saved.emails == ("me@a.com", "alias@a.com")
    assert saved.signature == "홍길동 드림\n010-0000-0000"
    assert saved.saved and saved.updated_at == NOW
    assert ProfileDraft.of(saved).apply(saved, now=NOW) == saved


@pytest.mark.parametrize(
    ("draft", "field"),
    [
        (ProfileDraft(name="", emails="me@a.com"), "name"),
        (ProfileDraft(name="나", emails=""), "emails"),
        (ProfileDraft(name="나", emails="me@a.com 잘못"), "emails"),
        (ProfileDraft(name="나", emails="me@a.com", signature="x" * 2001), "signature"),
    ],
)
def test_검증_오류(draft: ProfileDraft, field: str) -> None:
    with pytest.raises(InvalidInputError) as info:
        draft.apply(Profile(), now=NOW)
    assert field in info.value.errors


def test_이력_필드() -> None:
    profile = Profile(name="나", emails=("me@a.com",), signature="s")

    assert profile.id == "me"
    assert profile.audit_fields() == {"name": "나", "emails": ["me@a.com"], "signature": "s"}
