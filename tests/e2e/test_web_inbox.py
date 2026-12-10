"""메일 처리함 화면 (ADR 0016) — 카드 목록·배지·AI 정리·할 일 등록·완료·업무 아님. 가짜 LLM."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft
from tests.e2e.test_web_mail_digest import make_container
from tests.e2e.test_web_mails import BASE_URL, csrf, ok
from tests.fakes.llm import FakeLLM


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def container(tmp_path: Path, mail_root: Path, llm: FakeLLM) -> Iterator[Container]:
    """고객사 = STT 프로젝트. 응답 대기인 업무 메일 2통(프로젝트 회의·지난 회의록)."""
    c = make_container(tmp_path, mail_root, llm)
    org = c.organizations().create(OrganizationDraft(name="고객사", domains="client.example"))
    c.organizations().create(OrganizationDraft(name="협력사", domains="partner.example"))
    c.projects().create(ProjectDraft(code="STT", name="음성인식", org_id=org.id))
    c.mail_ingest().run()
    c.mail_classify().run()
    yield c
    c.close()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(container.web_app(), base_url=BASE_URL) as tc:
        yield tc


def cards(html: str) -> list[str]:
    return re.findall(r'<article class="inbox-card[^"]*" id="card-([\w-]+)"', html)


def test_처리함은_응답_대기_업무_메일_카드와_메뉴_배지(client: TestClient) -> None:
    html = ok(client, "/inbox")

    assert len(cards(html)) == 2
    assert "STT 연동 문의" not in html  # 내가 답한 스레드
    assert 'href="/inbox" aria-current="page"' in html
    assert "오늘 AI 비용 $0.00 / $1.00" in html and "자동 정리 꺼짐" in html
    assert ok(client, "/inbox/badge") == '<span class="badge badge-count">2</span>'


def test_카드에서_AI_정리하면_요약과_할_일_후보가_보인다(client: TestClient) -> None:
    first = cards(ok(client, "/inbox"))[0]

    res = client.post(f"/inbox/{first}/digest", headers={"x-csrf-token": csrf(client)})

    assert res.status_code == 200 and "HX-Retarget" not in res.headers
    assert cards(res.text) == [first]
    for text in ("견적서 수정 요청", "김과장", "할 일 후보", 'value="견적서 수정"'):
        assert text in res.text


def test_카드에서_할_일을_등록하면_할_일_목록에_들어간다(client: TestClient) -> None:
    first = cards(ok(client, "/inbox"))[0]
    token = csrf(client)
    card = client.post(f"/inbox/{first}/digest", headers={"x-csrf-token": token}).text
    [sid] = re.findall(r'<li id="isg-([\w-]+)">', card)

    res = client.post(
        f"/suggestions/{sid}/accept",
        data={"title": "견적서 수정해 보내기", "owner": "me", "due": "2026-12-04"},
        headers={"x-csrf-token": token},
    )

    assert res.status_code == 200, res.text
    assert "견적서 수정해 보내기" in ok(client, "/todos")
    assert "등록" in ok(client, "/inbox")  # 카드에 결정된 후보로 남는다


def test_검토_중이면_아래로_완료하면_빠진다(client: TestClient) -> None:
    first, second = cards(ok(client, "/inbox"))
    token = csrf(client)

    res = client.post(
        f"/inbox/{first}/handling", data={"status": "reviewing"}, headers={"x-csrf-token": token}
    )
    assert cards(res.text) == [first] and "검토 중</span>" in res.text
    assert cards(ok(client, "/inbox")) == [second, first]

    done = client.post(
        f"/inbox/{first}/handling",
        data={"status": "done", "method": "mail_reply"},
        headers={"x-csrf-token": token},
    )
    assert (done.status_code, done.text) == (200, "")  # 빈 응답 → 카드가 사라짐
    assert cards(ok(client, "/inbox")) == [second]


def test_완료_방법이_틀리면_카드_안에_오류(client: TestClient) -> None:
    first = cards(ok(client, "/inbox"))[0]

    res = client.post(
        f"/inbox/{first}/handling",
        data={"status": "done", "method": "other"},  # 기타는 메모가 있어야
        headers={"x-csrf-token": csrf(client)},
    )

    assert res.headers["HX-Retarget"] == f"#card-error-{first}"
    assert len(cards(ok(client, "/inbox"))) == 2


def test_업무_아님이면_빠지고_프로젝트를_고르면_카드에_반영(client: TestClient) -> None:
    html = ok(client, "/inbox")
    first, second = cards(html)
    stt = re.findall(r'<option value="([\w-]+)"[^>]*>STT · 음성인식</option>', html)[0]
    token = csrf(client)

    res = client.post(
        f"/inbox/{second}/project", data={"project": stt}, headers={"x-csrf-token": token}
    )
    assert re.search(rf'<option value="{stt}" selected>STT', res.text)

    gone = client.post(
        f"/inbox/{first}/project", data={"project": ""}, headers={"x-csrf-token": token}
    )
    assert (gone.status_code, gone.text) == (200, "")
    assert cards(ok(client, "/inbox")) == [second]
    assert client.post(f"/inbox/{second}/project", data={"project": ""}).status_code == 403
