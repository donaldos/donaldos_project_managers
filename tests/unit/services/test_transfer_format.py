"""내보내기 파일 형식 — 이 앱이 만든 JSON·CSV 만 읽고, 틀린 곳은 위치와 함께 알려 준다."""

from __future__ import annotations

import json

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.services.transfer_format import load


def error_of(text: str) -> str:
    with pytest.raises(InvalidInputError) as exc:
        load(text)
    return exc.value.errors["file"]


def doc(**fields: object) -> str:
    return json.dumps({"format": "dpm-export", "version": 1} | fields)


def test_빈_JSON_도_형식이_맞으면_빈_묶음() -> None:
    bundle = load(doc())
    assert (bundle.source, bundle.size, bundle.profile) == ("json", 0, None)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "비어"),
        ("{}", "DPM 에서 내보낸 파일이 아닙니다"),
        ('{"format": "dpm-export", "version": 2}', "읽을 수 없는 파일 형식"),
        ('{"format": "dpm-export", ', "JSON 형식 오류"),
        (doc(organizations={}), "'organizations' 는 목록"),
        (doc(contacts=[{"name": "가", "emails": "a@b.com"}]), "contacts 1번째 'emails'"),
        (doc(projects=[{"code": "P", "archived": "yes"}]), "projects 1번째 'archived'"),
        (doc(projects=[{"code": "P", "traits": {"keyword": "x"}}]), "traits 'keyword'"),
        ("이름,이메일\n가,a@b.com", "CSV 첫 줄"),
    ],
)
def test_틀린_파일(text: str, message: str) -> None:
    assert message in error_of(text)


def test_JSON_레코드() -> None:
    bundle = load(
        doc(
            organizations=[{"id": "o1", "name": "고객", "kind": "customer", "domains": ["c.com"]}],
            contacts=[{"id": "c1", "name": "가", "emails": ["a@c.com", "b@c.com"], "org_id": "o1"}],
            projects=[
                {
                    "id": "p1",
                    "code": "P",
                    "members": [{"contact_id": "c1", "role": "pm"}],
                    "traits": {"keyword": ["콜봇", "AICC"]},
                    "archived": True,
                }
            ],
            profile={"name": "나", "emails": ["me@x.com"], "signature": ""},
        )
    )
    org, contact, project = bundle.organizations[0], bundle.contacts[0], bundle.projects[0]
    assert (org.id, org.draft.domains) == ("o1", "c.com")
    assert (contact.draft.emails, contact.draft.org_id) == ("a@c.com\nb@c.com", "o1")
    assert project.archived and project.members[0].role == "pm"
    assert project.traits == (("keyword", "콜봇"), ("keyword", "AICC"))
    assert bundle.profile is not None and bundle.profile.emails == "me@x.com"


def test_CSV_는_BOM·빈_줄·짧은_줄을_받아들인다() -> None:
    bundle = load("﻿이름,이메일,소속,직책,전화,메모,보관\r\n홍길동,h@x.com\r\n,,,\r\n")
    assert bundle.source == "contacts.csv"
    assert [(c.draft.name, c.draft.emails, c.archived) for c in bundle.contacts] == [
        ("홍길동", "h@x.com", False)
    ]


def test_CSV_틀린_칸은_행_번호로() -> None:
    header = "이름,이메일,소속,직책,전화,메모,보관\n"
    assert "2행" in error_of(header + "가,,,,,,예\n")
    assert "3행" in error_of(header + "가\n나,,,,,,,,\n")


def test_프로젝트_CSV_상태·중요도_이름을_값으로() -> None:
    header = "코드,이름,고객사,유형,상태,중요도,시작일,종료일,설명,보관\n"
    bundle = load(header + "A,에이,고객,,유지보수,하,,,,\nB,비,,,끝,,,,,\n")
    a, b = bundle.projects
    assert (a.draft.status, a.draft.priority, a.org_name) == ("maintenance", "low", "고객")
    assert (b.draft.status, b.draft.priority) == ("끝", "medium")  # 틀린 값은 검증에서 걸린다
    assert a.draft.notion_url == ""  # Notion 열이 없던 이전 형식


def test_프로젝트_CSV_Notion_열() -> None:
    header = "코드,이름,고객사,유형,상태,중요도,시작일,종료일,설명,보관,Notion\n"
    bundle = load(header + "A,에이,,,,,,,,,https://www.notion.so/a\n")
    assert bundle.projects[0].draft.notion_url == "https://www.notion.so/a"
