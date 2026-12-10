"""Todo·AI 제안함 서비스 (4-1·4-2, ADR 0015) — 임시 SQLite + 가짜 LLM."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import NotFoundError
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.suggestions import SuggestionStatus
from dpm.domain.todos import TodoFilter, TodoOwner, TodoSource, TodoStatus
from dpm.services.audit import AuditService
from dpm.services.suggestions import SuggestionService
from dpm.services.todos import TodoService
from tests.fakes.clock import FixedClock
from tests.fakes.llm import FakeLLM, digest_data
from tests.integration.db.test_mail_digest import T0, service
from tests.integration.db.test_mail_find_threads import mail, seed

NOW = "'2026-12-03 00:00:00'"
TWO = [
    {"owner": "me", "text": "견적서 수정", "due": "2026-12-04"},
    {"owner": "other", "text": "자료 전달", "due": ""},
]


@pytest.fixture
def seeded(uow_factory: SqlAlchemyUnitOfWorkFactory, engine: Engine) -> SqlAlchemyUnitOfWorkFactory:
    seed(uow_factory, mail("q", "t1", T0), mail("r", "t1", T0, out=True))
    with engine.begin() as conn:
        for pid, archived in (("p1", "NULL"), ("p2", NOW)):
            conn.execute(
                text(
                    "INSERT INTO projects (id, code, name, type, status, priority, description, "
                    "notion_url, sort_order, archived_at, created_at, updated_at) VALUES "
                    f"('{pid}', '{pid.upper()}', '프로젝트', '', 'active', 'medium', '', '', 1, "
                    f"{archived}, {NOW}, {NOW})"
                )
            )
        conn.execute(
            text(
                "INSERT INTO thread_classifications VALUES "
                f"('t1', 'work', 'p1', 'rule', 'h', 2, {NOW})"
            )
        )
    return uow_factory


def todos(uow: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> TodoService:
    return TodoService(uow, clock, tz=ZoneInfo("Asia/Seoul"))


def digest_with(
    uow: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, items: list[dict[str, str]]
) -> FakeLLM:
    llm = FakeLLM(data=digest_data(todos=items))
    service(uow, clock, llm).digest("m-q", force=True)
    return llm


# ---------------------------------------------------------------- 제안함 (4-2)


def test_정리하면_할_일_후보가_제안함에_들어온다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    digest_with(seeded, clock, TWO)
    sg = SuggestionService(seeded, clock)

    items = sg.inbox()

    assert sg.count_pending() == 2
    assert {it.suggestion.payload["text"] for it in items} == {"견적서 수정", "자료 전달"}
    mine = next(it for it in items if it.suggestion.payload["owner"] == "me")
    assert mine.mail.id == "m-q"
    assert mine.defaults == {
        "title": "견적서 수정",
        "owner": "me",
        "due": "2026-12-04",
        "project_id": "p1",  # 스레드의 지금 분류
        "priority": "medium",
        "note": "",
    }
    assert set(sg.of_thread("t1")["m-q"]) == {"견적서 수정", "자료 전달"}


def test_그대로_등록하면_승인_고치면_수정_승인(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    digest_with(seeded, clock, TWO)
    sg = SuggestionService(seeded, clock)
    mine, other = sorted(sg.inbox(), key=lambda it: it.suggestion.payload["owner"])

    as_is = sg.accept_todo(mine.suggestion.id, mine.defaults | {"priority": "high"})
    changed = sg.accept_todo(other.suggestion.id, other.defaults | {"title": "자료 전달 받기"})

    assert (as_is.source, as_is.mail_id, as_is.project_id, as_is.due) == (
        TodoSource.MAIL,
        "m-q",
        "p1",
        date(2026, 12, 4),
    )
    states = {s.payload["text"]: s for s in sg.of_thread("t1")["m-q"].values()}
    assert states["견적서 수정"].status is SuggestionStatus.ACCEPTED  # 우선순위만 바꿈
    assert states["견적서 수정"].result_id == as_is.id
    assert states["자료 전달"].status is SuggestionStatus.EDITED
    assert changed.owner is TodoOwner.OTHER
    assert sg.count_pending() == 0
    with pytest.raises(InvalidStateError, match="이미 처리한"):
        sg.dismiss(mine.suggestion.id)
    assert AuditService(seeded).history("todo", as_is.id)[0].action == "created"


def test_무시하고_다시_정리해도_되살아나지_않는다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    digest_with(seeded, clock, TWO)
    sg = SuggestionService(seeded, clock)
    first = sg.inbox()
    sg.dismiss(
        next(it.suggestion.id for it in first if it.suggestion.payload["text"] == "견적서 수정")
    )

    clock.advance(minutes=5)
    digest_with(seeded, clock, [*TWO[:1], {"owner": "me", "text": "회의 잡기", "due": ""}])

    assert {it.suggestion.payload["text"] for it in sg.inbox()} == {"회의 잡기"}  # 자료 전달은 빠짐


def test_등록_입력이_잘못되면_아무것도_바뀌지_않는다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    digest_with(seeded, clock, TWO[:1])
    sg = SuggestionService(seeded, clock)
    [it] = sg.inbox()

    with pytest.raises(InvalidInputError):
        sg.accept_todo(it.suggestion.id, it.defaults | {"title": ""})
    with pytest.raises(InvalidInputError, match="프로젝트"):
        sg.accept_todo(it.suggestion.id, it.defaults | {"project_id": "p2"})  # 보관된 프로젝트
    with pytest.raises(NotFoundError):
        sg.dismiss("없음")

    assert sg.count_pending() == 1
    assert todos(seeded, clock).find(TodoFilter(status=None)) == []


# ---------------------------------------------------------------- Todo (4-1)


def test_직접_추가·고치기·완료·목록_순서(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    svc = todos(seeded, clock)
    late = svc.create({"title": "나중", "due": "2026-12-20"})
    soon = svc.create({"title": "먼저", "due": "2026-12-05", "project_id": "p1"})
    none = svc.create({"title": "기한 없음", "owner": "other"})

    svc.update(late.id, {"title": "나중(수정)", "due": "2026-12-20", "note": "메모"})
    clock.advance(minutes=1)
    svc.set_status(soon.id, "done")

    open_ = [v.todo.title for v in svc.find(TodoFilter())]
    every = [v.todo.title for v in svc.find(TodoFilter(status=None))]
    assert open_ == ["나중(수정)", "기한 없음"]
    assert every == ["나중(수정)", "기한 없음", "먼저"]  # 할 일 먼저, 기한 빠른 순, 기한 없음은 뒤
    assert [v.todo.title for v in svc.find(TodoFilter(status=None, owner=TodoOwner.OTHER))] == [
        "기한 없음"
    ]
    assert [v.todo.title for v in svc.find(TodoFilter(status=None, project_id="p1"))] == ["먼저"]
    assert svc.get(soon.id).status is TodoStatus.DONE
    assert none.source is TodoSource.MANUAL
    history = AuditService(seeded).history("todo", late.id)
    assert [e.action for e in history] == ["updated", "created"]
    with pytest.raises(NotFoundError):
        svc.set_status("없음", "done")


def test_메일에서_온_할_일은_스레드로_이어진다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    digest_with(seeded, clock, TWO[:1])
    sg = SuggestionService(seeded, clock)
    [it] = sg.inbox()
    sg.accept_todo(it.suggestion.id, it.defaults)

    [view] = todos(seeded, clock).find(TodoFilter())

    assert (view.thread_id, view.todo.mail_id) == ("t1", "m-q")
    assert todos(seeded, clock).today() == date(2026, 12, 3)  # FixedClock 09:00 UTC → 서울 18시
