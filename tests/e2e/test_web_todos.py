"""할 일 (4-1) · AI 제안함 (4-2) 화면 — 가짜 LLM 으로 정리 → 제안 → 등록 → 목록."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from tests.e2e.test_web_mail_digest import first_thread, make_container
from tests.e2e.test_web_mails import BASE_URL, csrf, ok
from tests.fakes.llm import FakeLLM, digest_data

TODOS = [
    {"owner": "me", "text": "견적서 수정", "due": "2026-12-04"},
    {"owner": "other", "text": "자료 전달", "due": ""},
]


@pytest.fixture
def container(tmp_path: Path, mail_root: Path) -> Iterator[Container]:
    c = make_container(tmp_path, mail_root, FakeLLM(data=digest_data(todos=TODOS)))
    c.mail_ingest().run()
    yield c
    c.close()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(container.web_app(), base_url=BASE_URL) as tc:
        yield tc


def digest_first(client: TestClient) -> tuple[str, str]:
    """첫 스레드의 받은 메일을 AI 정리한다. (스레드 주소, 메일 id)."""
    url, (received, _) = first_thread(client)
    res = client.post(f"/mails/{received}/digest", headers={"x-csrf-token": csrf(client)})
    assert res.status_code == 200
    return url, received


def suggestion_ids(html: str) -> list[str]:
    return re.findall(r'<li class="suggestion" id="sg-([\w-]+)"', html)


def test_메뉴에_할_일과_제안함(client: TestClient) -> None:
    html = ok(client, "/")

    assert 'href="/todos"' in html and 'href="/suggestions"' in html
    assert 'hx-get="/suggestions/badge"' in html
    assert ok(client, "/suggestions/badge") == ""  # 제안이 없으면 숫자도 없음


def test_정리하면_제안함에_들어오고_정리_블록에_상태가_보인다(client: TestClient) -> None:
    url, received = digest_first(client)

    inbox = ok(client, "/suggestions")
    thread = ok(client, url)

    assert "견적서 수정" in inbox and "자료 전달" in inbox
    assert f"#mail-{received}" in inbox  # 근거 메일 링크
    assert 'value="2026-12-04"' in inbox  # 기한이 폼 기본값으로
    assert ">2</span>" in ok(client, "/suggestions/badge")
    assert "검토 대기" in thread and 'href="/suggestions"' in thread


def test_등록하면_할_일_목록에_무시하면_사라진다(client: TestClient) -> None:
    url, _ = digest_first(client)
    first, second = suggestion_ids(ok(client, "/suggestions"))
    token = {"x-csrf-token": csrf(client)}

    done = client.post(
        f"/suggestions/{first}/accept",
        data={
            "title": "견적서 수정본 보내기",
            "owner": "me",
            "due": "2026-12-04",
            "priority": "high",
        },
        headers=token,
    )
    gone = client.post(f"/suggestions/{second}/dismiss", headers=token)

    assert "등록했습니다" in done.text and "견적서 수정본 보내기" in done.text
    assert "무시했습니다" in gone.text
    assert suggestion_ids(ok(client, "/suggestions")) == []
    todos = ok(client, "/todos")
    assert "견적서 수정본 보내기" in todos and "중요" in todos
    assert "/mails/threads/" in todos  # 출처 메일로
    thread = ok(client, url)
    assert "고쳐서 등록" in thread and "무시" in thread


def test_등록_입력이_틀리면_그_제안_아래에_오류(client: TestClient) -> None:
    digest_first(client)
    sid = suggestion_ids(ok(client, "/suggestions"))[0]

    res = client.post(
        f"/suggestions/{sid}/accept",
        data={"title": "", "due": "내일"},
        headers={"x-csrf-token": csrf(client)},
    )

    assert res.headers["HX-Retarget"] == f"#sg-error-{sid}"
    assert "할 일을 적으세요" in res.text and "YYYY-MM-DD" in res.text


def test_직접_추가하고_완료·다시_열기_고치기(client: TestClient) -> None:
    token = {"x-csrf-token": csrf(client)}

    res = client.post("/todos", data={"title": "주간보고 쓰기", "due": "2026-12-01"}, headers=token)
    assert res.headers.get("HX-Refresh") == "true"
    html = ok(client, "/todos")
    assert "주간보고 쓰기" in html and "todo-overdue" in html  # 오늘(12-03)보다 기한이 앞섬
    tid = re.findall(r'<tr class="[^"]*" id="todo-([\w-]+)"', html)[0]

    client.post(f"/todos/{tid}/status", data={"status": "done"}, headers=token)
    assert "주간보고 쓰기" not in ok(client, "/todos")  # 기본은 할 일만
    assert "주간보고 쓰기" in ok(client, "/todos?status=done")
    client.post(f"/todos/{tid}/status", data={"status": "open"}, headers=token)

    edit = client.post(
        f"/todos/{tid}",
        data={"title": "주간보고 제출", "owner": "me", "note": "금요일"},
        headers=token,
    )
    assert edit.headers.get("HX-Redirect") == "/todos"
    page = ok(client, f"/todos/{tid}")
    assert "주간보고 제출" in page and "변경 이력" in page
    history = ok(client, "/history")
    assert "할 일" in history and "주간보고 제출" in history


def test_없는_할_일은_404(client: TestClient) -> None:
    assert client.get("/todos/없음").status_code == 404
