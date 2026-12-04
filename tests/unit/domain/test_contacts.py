"""담당자 domain — 이메일 정규화, 입력 검증, 상태 전환."""

from __future__ import annotations

import pytest

from dpm.domain.contacts import Contact, ContactDraft, email_domain, normalize_email
from dpm.domain.errors import InvalidInputError, InvalidStateError
from tests.fakes.clock import DEFAULT_NOW as NOW


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Hong@Example.COM", "hong@example.com"),
        (" <gil.dong+tag@mail.example.co.kr> ", "gil.dong+tag@mail.example.co.kr"),
    ],
)
def test_이메일_정규화(raw: str, expected: str) -> None:
    assert normalize_email(raw) == expected
    assert email_domain(expected) == expected.rpartition("@")[2]


@pytest.mark.parametrize(
    "raw", ["", "hong", "@example.com", "hong@", "hong@localhost", "a b@x.com"]
)
def test_이메일_형식_오류(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_email(raw)


def test_입력_정규화와_중복_제거() -> None:
    fields = ContactDraft(
        name="  홍  길동 ",
        emails="Hong@acme.com, hong@ACME.com\n gd@acme.co.kr ;",
        org_id=" ",
        title=" 과장 ",
        phone="010-1234-5678",
    ).validate()

    assert fields.name == "홍 길동"
    assert fields.emails == ("hong@acme.com", "gd@acme.co.kr")
    assert fields.org_id is None
    assert fields.title == "과장"


def test_잘못된_입력은_필드별로() -> None:
    with pytest.raises(InvalidInputError) as info:
        ContactDraft(name="", emails="ok@a.com 잘못", phone="전화번호").validate()

    assert set(info.value.errors) == {"name", "emails", "phone"}
    assert "잘못" in info.value.errors["emails"]


def test_이메일_없이도_등록할_수_있다() -> None:
    assert ContactDraft(name="홍길동").validate().emails == ()


def test_대표_주소와_상태_전환() -> None:
    fields = ContactDraft(name="홍길동", emails="a@x.com b@x.com").validate()
    contact = Contact.create(id="c1", fields=fields, now=NOW)

    assert contact.primary_email == "a@x.com"
    assert ContactDraft.of(contact).validate() == fields

    with pytest.raises(InvalidStateError):
        contact.check_deletable("홍길동")
    archived = contact.archive(now=NOW)
    with pytest.raises(InvalidInputError):
        archived.check_deletable("홍")
    archived.check_deletable("홍길동")
    assert archived.audit_fields()["emails"] == ["a@x.com", "b@x.com"]
    assert Contact.AUDIT_ENTITY == "contact"
