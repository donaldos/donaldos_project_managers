"""프로젝트 domain — 입력 검증·정규화, 상태 전환, 이력 필드."""

from __future__ import annotations

from datetime import date

import pytest

from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.projects import (
    Priority,
    Project,
    ProjectDraft,
    ProjectStatus,
    normalize_notion_url,
)
from tests.fakes.clock import DEFAULT_NOW

NOW = DEFAULT_NOW


def make(**overrides: str) -> Project:
    draft = ProjectDraft(**({"code": "P-1", "name": "첫 프로젝트"} | overrides))
    return Project.create(id="id-1", fields=draft.validate(), sort_order=1, now=NOW)


def errors_of(draft: ProjectDraft) -> dict[str, str]:
    with pytest.raises(InvalidInputError) as info:
        draft.validate()
    return info.value.errors


# ---------------------------------------------------------------- 검증


def test_기본값과_정규화() -> None:
    fields = ProjectDraft(code="  P-1 ", name="  여러   칸  이름 ", org_id=" ").validate()

    assert fields.code == "P-1"
    assert fields.name == "여러 칸 이름"
    assert fields.org_id is None
    assert fields.status is ProjectStatus.ACTIVE
    assert fields.priority is Priority.MEDIUM
    assert (fields.start_date, fields.end_date) == (None, None)


def test_필수값이_없으면_필드별_오류를_한꺼번에_알려준다() -> None:
    errors = errors_of(ProjectDraft(code="", name=" "))

    assert set(errors) == {"code", "name"}


@pytest.mark.parametrize("code", ["P 1", "-P1", "P/1", "x" * 51])
def test_코드_형식(code: str) -> None:
    assert "code" in errors_of(ProjectDraft(code=code, name="n"))


@pytest.mark.parametrize("code", ["P-1", "prj_2026.01", "한글코드", "A"])
def test_허용되는_코드(code: str) -> None:
    assert ProjectDraft(code=code, name="n").validate().code == code


def test_모르는_상태·중요도는_오류() -> None:
    errors = errors_of(ProjectDraft(code="P", name="n", status="done", priority="urgent"))

    assert set(errors) == {"status", "priority"}


def test_날짜_형식과_기간() -> None:
    assert "start_date" in errors_of(ProjectDraft(code="P", name="n", start_date="2026/12/01"))
    errors = errors_of(
        ProjectDraft(code="P", name="n", start_date="2026-12-10", end_date="2026-12-01")
    )
    assert errors == {"end_date": "종료일이 시작일보다 앞설 수 없습니다"}

    fields = ProjectDraft(code="P", name="n", start_date="2026-12-01", end_date="2026-12-01")
    assert fields.validate().start_date == date(2026, 12, 1)


def test_수정_폼_초기값은_엔티티와_왕복된다() -> None:
    project = make(org_id="org-1", start_date="2026-01-02", status="closed", priority="low")

    again = project.edit(ProjectDraft.of(project).validate(), now=NOW)
    assert again == project


# ---------------------------------------------------------------- 상태 전환


def test_보관과_복원() -> None:
    project = make()

    archived = project.archive(now=NOW)
    assert archived.archived and archived.archived_at == NOW
    with pytest.raises(InvalidStateError):
        archived.archive(now=NOW)

    restored = archived.restore(now=NOW)
    assert not restored.archived
    with pytest.raises(InvalidStateError):
        restored.restore(now=NOW)


def test_완전_삭제는_보관된_것만_코드를_정확히_입력해야() -> None:
    project = make()
    with pytest.raises(InvalidStateError):
        project.check_deletable("P-1")

    archived = project.archive(now=NOW)
    with pytest.raises(InvalidInputError):
        archived.check_deletable("p-1")
    archived.check_deletable(" P-1 ")  # 앞뒤 공백은 허용


def test_이력_필드는_JSON_값이고_정렬_순서는_뺀다() -> None:
    fields = make(start_date="2026-12-01").audit_fields()

    assert fields["start_date"] == "2026-12-01"
    assert fields["status"] == "active"
    assert "sort_order" not in fields
    assert Project.AUDIT_ENTITY == "project"


# ---------------------------------------------------------------- Notion 링크


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("  https://www.notion.so/My-Page-0123abcd  ", "https://www.notion.so/My-Page-0123abcd"),
        ("www.notion.so/My-Page-0123", "https://www.notion.so/My-Page-0123"),  # https:// 생략
        ("https://acme.notion.site/Page-1?pvs=4", "https://acme.notion.site/Page-1?pvs=4"),
        ("https://notion.com/x", "https://notion.com/x"),
        ("HTTPS://WWW.NOTION.SO/x", "HTTPS://WWW.NOTION.SO/x"),
    ],
)
def test_Notion_링크_허용(raw: str, expected: str) -> None:
    assert normalize_notion_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "javascript:alert(1)",  # 링크로 쓰이므로 다른 스킴은 막는다
        "http://www.notion.so/x",  # https 만
        "https://evil.example/notion.so",
        "https://notion.so.evil.example/x",
        "https://evilnotion.so/x",
        "https://www.notion.so/a b",
        "https://www.notion.so/" + "a" * 500,
    ],
)
def test_Notion_링크_거부(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_notion_url(raw)


def test_Notion_링크는_폼_검증·수정_폼·이력에_들어간다() -> None:
    with pytest.raises(InvalidInputError) as exc:
        ProjectDraft(code="P", name="n", notion_url="https://example.com").validate()
    assert "Notion" in exc.value.errors["notion_url"]

    project = make(notion_url="www.notion.so/abc")
    assert project.notion_url == "https://www.notion.so/abc"
    assert ProjectDraft.of(project).notion_url == "https://www.notion.so/abc"
    assert project.audit_fields()["notion_url"] == "https://www.notion.so/abc"
