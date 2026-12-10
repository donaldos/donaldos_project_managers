"""AI 제안함 도메인 (4-2) — 정리의 할 일 후보 → 제안, 승인·무시."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from itertools import count
from typing import Any

import pytest

from dpm.domain.errors import InvalidStateError
from dpm.domain.mail_digest import MailDigest, parse_digest
from dpm.domain.suggestions import (
    Suggestion,
    SuggestionKind,
    SuggestionStatus,
    plan_todo_suggestions,
    suggestion_key,
)
from tests.fakes.clock import DEFAULT_NOW
from tests.fakes.llm import digest_data

LATER = DEFAULT_NOW + timedelta(hours=1)


def digest(*todos: dict[str, Any]) -> MailDigest:
    return parse_digest(
        digest_data(todos=list(todos)),
        mail_id="m1",
        model="claude-sonnet-5-5",
        input_hash="h",
        used_body=True,
        now=DEFAULT_NOW,
    )


def ids() -> Iterator[str]:
    return (f"s{i}" for i in count(1))


def plan(d: MailDigest, existing: list[Suggestion] | None = None):  # type: ignore[no-untyped-def]
    gen = ids()
    return plan_todo_suggestions(d, existing or [], now=DEFAULT_NOW, new_id=lambda: next(gen))


def test_할_일_후보마다_검토_대기_제안() -> None:
    p = plan(
        digest(
            {"owner": "me", "text": "견적서 수정", "due": "2026-12-04"},
            {"owner": "other", "text": "자료 전달", "due": ""},
            {"owner": "me", "text": "견적서  수정", "due": ""},  # 공백만 다른 같은 일
        )
    )

    assert [s.payload for s in p.add] == [
        {"text": "견적서 수정", "owner": "me", "due": "2026-12-04"},
        {"text": "자료 전달", "owner": "other", "due": ""},
    ]
    assert all(s.status is SuggestionStatus.PENDING and s.mail_id == "m1" for s in p.add)
    assert p.drop == ()


def test_열쇠는_메일·내용으로_정하고_공백·대소문자는_무시() -> None:
    key = suggestion_key(SuggestionKind.TODO, "m1", "Send  Quote")

    assert key == suggestion_key(SuggestionKind.TODO, "m1", " send quote ")
    assert key != suggestion_key(SuggestionKind.TODO, "m2", "send quote")


def test_다시_정리하면_검토_전_제안만_바꾸고_결정한_것은_둔다() -> None:
    first = plan(digest({"owner": "me", "text": "A"}, {"owner": "me", "text": "B"})).add
    decided = first[0].dismiss(now=LATER)  # A 는 무시했고 B 는 아직
    again = plan(
        digest({"owner": "me", "text": "A"}, {"owner": "me", "text": "C"}), [decided, first[1]]
    )

    assert [s.payload["text"] for s in again.add] == ["C"]  # A 는 다시 만들지 않는다
    assert again.drop == (first[1].id,)  # 사라진 후보 B 는 지운다


def test_승인과_무시는_검토_대기에서만() -> None:
    s = plan(digest({"owner": "me", "text": "A"})).add[0]

    edited = s.accept("todo-1", edited=True, now=LATER)
    accepted = s.accept("todo-1", edited=False, now=LATER)

    assert (edited.status, edited.result_id, edited.decided_at) == (
        SuggestionStatus.EDITED,
        "todo-1",
        LATER,
    )
    assert accepted.status is SuggestionStatus.ACCEPTED
    with pytest.raises(InvalidStateError, match="이미 처리한"):
        accepted.dismiss(now=LATER)
