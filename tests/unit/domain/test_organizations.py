"""조직 domain — 도메인 정규화, 입력 검증, 상태 전환."""

from __future__ import annotations

import pytest

from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.organizations import (
    Organization,
    OrganizationDraft,
    OrgKind,
    normalize_domain,
)
from tests.fakes.clock import DEFAULT_NOW as NOW


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Example.COM", "example.com"),
        (" @example.co.kr ", "example.co.kr"),
        ("Hong.GilDong@Mail.Example.com", "mail.example.com"),
        ("example.com.", "example.com"),
        ("www.his21.co.kr", "his21.co.kr"),  # 웹사이트 주소를 넣은 경우
        ("https://WWW.Example.com/about?x=1", "example.com"),
        ("http://mail.example.com/", "mail.example.com"),
    ],
)
def test_도메인_정규화(raw: str, expected: str) -> None:
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("raw", ["", "localhost", "exa mple.com", "-a.com", "a..com", "a.c"])
def test_도메인_형식_오류(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_domain(raw)


def test_도메인_목록은_줄바꿈·쉼표로_나누고_중복을_없앤다() -> None:
    draft = OrganizationDraft(name=" 에이씨미 ", domains="acme.com, ACME.com\n@acme.co.kr;;")

    fields = draft.validate()

    assert fields.name == "에이씨미"
    assert fields.kind is OrgKind.CUSTOMER
    assert fields.domains == ("acme.com", "acme.co.kr")


def test_잘못된_입력은_필드별로_알려준다() -> None:
    with pytest.raises(InvalidInputError) as info:
        OrganizationDraft(name="", kind="vendor", domains="ok.com bad").validate()

    assert set(info.value.errors) == {"name", "kind", "domains"}
    assert "bad" in info.value.errors["domains"]


def test_보관·복원·삭제_조건() -> None:
    org = Organization.create(id="o1", fields=OrganizationDraft(name="ACME").validate(), now=NOW)
    with pytest.raises(InvalidStateError):
        org.check_deletable("ACME")

    archived = org.archive(now=NOW)
    with pytest.raises(InvalidInputError):
        archived.check_deletable("acme")
    archived.check_deletable("ACME")
    assert not archived.restore(now=NOW).archived


def test_수정_폼_초기값_왕복() -> None:
    fields = OrganizationDraft(name="A", kind="partner", domains="a.com b.com", note="메모")
    org = Organization.create(id="o1", fields=fields.validate(), now=NOW)

    assert OrganizationDraft.of(org).validate() == fields.validate()
    assert org.audit_fields()["domains"] == ["a.com", "b.com"]
