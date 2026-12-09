"""메일 AI 정리 화면 (ADR 0014) — 가짜 LLM 으로 버튼·결과 블록·오류 알림·꺼진 상태."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import AIConfig, MailAccount, MailConfig, MeConfig, PathsConfig, Settings
from tests.e2e.test_web_mails import BASE_URL, ME, csrf, ok
from tests.fakes.clock import FixedClock
from tests.fakes.llm import FakeLLM


def make_container(tmp_path: Path, mail_root: Path, llm: FakeLLM | None, **ai: object) -> Container:
    settings = Settings(
        me=MeConfig(name="나", emails=[ME]),
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(accounts=[MailAccount(name="회사", kind="eml_dir", path=mail_root)]),
        ai=AIConfig(**{"send_body": True, **ai}),  # type: ignore[arg-type]
    )
    return Container(settings=settings, clock=FixedClock(), llm=llm)


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(tmp_path: Path, mail_root: Path, llm: FakeLLM) -> Iterator[TestClient]:
    c = make_container(tmp_path, mail_root, llm)
    c.mail_ingest().run()
    with TestClient(c.web_app(), base_url=BASE_URL) as tc:
        yield tc
    c.close()


def first_thread(client: TestClient) -> tuple[str, list[str]]:
    """STT 스레드: [받은 메일, 내 답장]."""
    url = re.findall(r'href="(/mails/threads/[\w-]+)"', ok(client, "/mails"))[0]
    return url, re.findall(r'id="mail-([\w-]+)"', ok(client, url))


def test_받은_메일에만_정리_버튼(client: TestClient) -> None:
    url, (received, sent) = first_thread(client)

    html = ok(client, url)

    assert f'hx-post="/mails/{received}/digest"' in html
    assert f'hx-post="/mails/{sent}/digest"' not in html
    assert ">AI 정리</button>" in html


def test_정리하면_블록이_결과로_바뀌고_다시_열어도_보인다(client: TestClient, llm: FakeLLM) -> None:
    url, (received, _) = first_thread(client)

    res = client.post(f"/mails/{received}/digest", headers={"x-csrf-token": csrf(client)})

    assert res.status_code == 200 and "HX-Retarget" not in res.headers
    assert res.text.lstrip().startswith(f'<section class="digest" id="digest-{received}"')
    for text in ("견적서 수정 요청", "요청사항", "김과장", "~2026-12-04", "대응방안", "할 일 후보"):
        assert text in res.text
    assert ">다시 정리</button>" in res.text and 'name="force" value="1"' in res.text
    assert "hello" in llm.calls[0]["prompt"]  # 본문(가짜 eml 의 hello)을 보냈다
    assert "견적서 수정 요청" in ok(client, url)


def test_AI_오류는_버튼_옆에(client: TestClient, llm: FakeLLM) -> None:
    url, (received, sent) = first_thread(client)
    llm.error = "요청 한도를 넘었습니다. 잠시 뒤 다시 시도하세요"
    token = csrf(client)

    res = client.post(f"/mails/{received}/digest", headers={"x-csrf-token": token})
    out = client.post(f"/mails/{sent}/digest", headers={"x-csrf-token": token})

    # 화면 위쪽 알림은 스크롤에 가려 안 보이므로, 그 메일의 버튼 아래 자리로
    assert res.headers["HX-Retarget"] == f"#digest-error-{received}" and "요청 한도" in res.text
    assert f'id="digest-error-{received}"' in ok(client, url)
    assert "받은 메일에만" in out.text
    assert client.post(f"/mails/{received}/digest").status_code == 403  # CSRF


def test_AI_가_꺼져_있으면_버튼_대신_안내(tmp_path: Path, mail_root: Path) -> None:
    c = make_container(tmp_path, mail_root, None, enabled=False)
    c.mail_ingest().run()
    with TestClient(c.web_app(), base_url=BASE_URL) as tc:
        url, (received, _) = first_thread(tc)
        html = ok(tc, url)
        res = tc.post(f"/mails/{received}/digest", headers={"x-csrf-token": csrf(tc)})
    c.close()

    assert "AI 정리가 꺼져 있습니다" in html
    assert f'hx-post="/mails/{received}/digest"' not in html
    assert "꺼져" in res.text and res.headers["HX-Retarget"] == f"#digest-error-{received}"
