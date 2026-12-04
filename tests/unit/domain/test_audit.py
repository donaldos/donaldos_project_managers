"""변경 이력 diff 규칙."""

from __future__ import annotations

from dpm.domain.audit import AuditAction, field_diff


def test_생성은_값이_있는_모든_필드() -> None:
    assert field_diff(None, {"a": 1, "b": None, "c": ""}) == {"a": [None, 1], "c": [None, ""]}


def test_삭제는_마지막_값을_남긴다() -> None:
    assert field_diff({"a": 1, "b": ["x"]}, None) == {"a": [1, None], "b": [["x"], None]}


def test_수정은_바뀐_필드만() -> None:
    before = {"a": 1, "b": "same", "c": ["x"]}
    after = {"a": 2, "b": "same", "c": ["x", "y"]}

    assert field_diff(before, after) == {"a": [1, 2], "c": [["x"], ["x", "y"]]}


def test_새로_생긴_필드도_차이로_본다() -> None:
    assert field_diff({"a": 1}, {"a": 1, "b": 2}) == {"b": [None, 2]}


def test_바뀐_것이_없으면_빈_diff() -> None:
    assert field_diff({"a": 1}, {"a": 1}) == {}


def test_동작_이름() -> None:
    assert [a.value for a in AuditAction] == [
        "created",
        "updated",
        "archived",
        "restored",
        "deleted",
    ]
    assert AuditAction.ARCHIVED.label == "보관"
