"""Todo 도메인 (4-1) — 입력 검사·상태 바꾸기·지연·목록 조건."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from dpm.domain.errors import InvalidInputError
from dpm.domain.projects import Priority
from dpm.domain.todos import (
    TITLE_MAX,
    Todo,
    TodoFields,
    TodoFilter,
    TodoOwner,
    TodoSource,
    TodoStatus,
)
from tests.fakes.clock import DEFAULT_NOW


def fields(**over: str) -> TodoFields:
    return TodoFields.parse({"title": "견적서 회신", **over})


def todo(**over: str) -> Todo:
    return Todo.create(fields(**over), id="t1", source=TodoSource.MANUAL, now=DEFAULT_NOW)


def test_기본값은_나_중간_기한없음() -> None:
    f = TodoFields.parse({"title": "  견적서   회신 "})

    assert (f.title, f.owner, f.priority, f.due, f.project_id) == (
        "견적서 회신",
        TodoOwner.ME,
        Priority.MEDIUM,
        None,
        None,
    )


def test_입력값을_읽는다() -> None:
    f = fields(owner="other", priority="high", due="2026-12-12", project_id="p1", note=" 메모 ")

    assert (f.owner, f.priority, f.due, f.project_id, f.note) == (
        TodoOwner.OTHER,
        Priority.HIGH,
        date(2026, 12, 12),
        "p1",
        "메모",
    )


def test_잘못된_입력은_필드별로_모은다() -> None:
    with pytest.raises(InvalidInputError) as err:
        TodoFields.parse({"title": "x" * (TITLE_MAX + 1), "due": "12/12", "note": "n" * 1001})

    assert set(err.value.errors) == {"title", "due", "note"}
    with pytest.raises(InvalidInputError, match="할 일을 적으세요"):
        TodoFields.parse({"title": "   "})


def test_새_할_일은_열림() -> None:
    t = todo()

    assert (t.status, t.source, t.closed_at, t.created_at) == (
        TodoStatus.OPEN,
        TodoSource.MANUAL,
        None,
        DEFAULT_NOW,
    )


def test_완료하면_닫힌_시각_다시_열면_지운다() -> None:
    later = DEFAULT_NOW + timedelta(hours=1)
    done = todo().set_status("done", now=later)
    reopened = done.set_status("open", now=later)

    assert (done.status, done.closed_at) == (TodoStatus.DONE, later)
    assert (reopened.status, reopened.closed_at) == (TodoStatus.OPEN, None)
    assert done.set_status("done", now=later) is done  # 같은 상태면 그대로
    with pytest.raises(InvalidInputError):
        todo().set_status("finished", now=later)


def test_기한이_지난_열린_할_일만_지연() -> None:
    today = date(2026, 12, 10)

    assert todo(due="2026-12-09").overdue(today) is True
    assert todo(due="2026-12-10").overdue(today) is False
    assert todo().overdue(today) is False
    assert todo(due="2026-12-09").set_status("done", now=DEFAULT_NOW).overdue(today) is False


def test_고치면_값과_수정_시각만_바뀐다() -> None:
    later = DEFAULT_NOW + timedelta(minutes=5)
    t = todo().edit(fields(title="수정", owner="other"), now=later)

    assert (t.title, t.owner, t.updated_at, t.created_at) == (
        "수정",
        TodoOwner.OTHER,
        later,
        DEFAULT_NOW,
    )
    assert t.audit_fields()["owner"] == "other"


def test_목록_조건() -> None:
    assert TodoFilter.of() == TodoFilter(TodoStatus.OPEN, None, None)
    assert TodoFilter.of(status="all", owner="other", project=" p1 ") == TodoFilter(
        None, TodoOwner.OTHER, "p1"
    )
    assert TodoFilter.of(status="weird", owner="boss").status is TodoStatus.OPEN
