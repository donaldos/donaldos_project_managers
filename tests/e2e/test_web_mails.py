"""메일 화면 e2e — 가짜 eml 폴더를 수집한 뒤 목록·필터·스레드·본문·원문 내려받기."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import MailAccount, MailConfig, MeConfig, PathsConfig, Settings
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft
from tests.fakes.clock import FixedClock
from tests.fakes.eml import b_word, eml_bytes, eml_with_attachment, write_eml

BASE_URL = "http://127.0.0.1:8790"
ME = "me@us.example"


@pytest.fixture
def mail_root(tmp_path: Path) -> Path:
    root = tmp_path / "MailBackup"
    when = FixedClock().now() - timedelta(hours=1)

    def put(ref: str, data: bytes) -> None:
        write_eml(root, ref, data, mtime=when)

    # 스레드 1: 고객 질문 → 내 답장 (응답 완료)
    put("Inbox/q.eml", eml_bytes(message_id="<q@x>", subject=b_word("STT 연동 문의")))
    put(
        "Sent/r.eml",
        eml_bytes(
            message_id="<r@x>",
            sender=f"Me <{ME}>",
            to="Kim <kim@client.example>",
            subject="Re: " + b_word("STT 연동 문의"),
            date="Thu, 03 Dec 2026 11:00:00 +0900",
            extra=b"In-Reply-To: <q@x>",
        ),
    )
    # 스레드 2: 첨부 있는 받은 메일 (응답 대기)
    put("Inbox/att.eml", eml_with_attachment(f'filename="{b_word("견적서.pdf")}"'))
    # 스레드 3: 3주 전 메일, 다른 보낸 사람
    put(
        "Inbox/old.eml",
        eml_bytes(
            message_id="<old@x>",
            sender=f"{b_word('이대리')} <lee@partner.example>",
            subject=b_word("지난 회의록"),
            date="Thu, 12 Nov 2026 10:00:00 +0900",
        ),
    )
    return root


@pytest.fixture
def container(tmp_path: Path, mail_root: Path) -> Iterator[Container]:
    settings = Settings(
        me=MeConfig(name="나", emails=[ME]),
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(accounts=[MailAccount(name="회사", kind="eml_dir", path=mail_root)]),
    )
    c = Container(settings=settings, clock=FixedClock())
    yield c
    c.close()


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(container.web_app(), base_url=BASE_URL) as c:
        yield c


def ok(client: TestClient, url: str) -> str:
    res = client.get(url)
    assert res.status_code == 200, res.text
    return res.text


def subjects(html: str) -> list[str]:
    return re.findall(r'<a href="/mails/threads/[\w-]+">([^<]+)</a>', html)


def test_가져온_메일이_없으면_안내(client: TestClient) -> None:
    html = ok(client, "/mails")

    assert "아직 가져온 메일이 없습니다" in html
    assert 'href="/mails" aria-current="page"' in html  # 메뉴


def test_스레드_목록과_필터(container: Container, client: TestClient) -> None:
    [report] = container.mail_ingest().run()
    assert (report.new, report.new_threads) == (4, 3)

    html = ok(client, "/mails")
    assert subjects(html) == ["Re: STT 연동 문의", "프로젝트 회의", "지난 회의록"]
    assert "모두 4통" in html
    assert html.count("응답 대기</span>") == 2  # 첨부 메일·지난 회의록 (STT 는 내가 답함)
    assert "📎" in html

    assert subjects(ok(client, "/mails?awaiting=1")) == [
        "프로젝트 회의",
        "지난 회의록",
    ]  # 예전 주소
    assert subjects(ok(client, "/mails?days=7")) == ["Re: STT 연동 문의", "프로젝트 회의"]
    assert subjects(ok(client, "/mails?sender=이대리")) == ["지난 회의록"]
    assert subjects(ok(client, "/mails?q=kim%40client")) == [
        "Re: STT 연동 문의",
        "프로젝트 회의",
    ]  # 받는 사람 주소로도 찾는다
    assert subjects(ok(client, "/mails?q=100%25")) == []  # % 는 글자 그대로
    assert "조건에 맞는 메일이 없습니다" in ok(client, "/mails?q=없는말")
    assert subjects(ok(client, "/mails?days=abc&page=-1")) == subjects(html)  # 틀린 값은 무시


def test_스레드_상세·본문·원문(container: Container, client: TestClient) -> None:
    container.mail_ingest().run()
    thread_url = re.findall(r'href="(/mails/threads/[\w-]+)"', ok(client, "/mails"))[0]

    html = ok(client, thread_url)
    assert "STT 연동 문의" in html and "2통" in html
    assert "받음" in html and "보냄" in html
    mail_ids = re.findall(r'id="mail-([\w-]+)"', html)
    assert len(mail_ids) == 2
    assert f'hx-get="/mails/{mail_ids[1]}/body" hx-trigger="load"' in html  # 마지막 메일은 바로

    assert "hello" in ok(client, f"/mails/{mail_ids[0]}/body")

    res = client.get(f"/mails/{mail_ids[0]}/original")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("message/rfc822")
    assert res.headers["content-disposition"].startswith('attachment; filename="q.eml"')
    assert b"Message-ID: <q@x>" in res.content


def test_본문_접기·인용_접기(container: Container, client: TestClient, mail_root: Path) -> None:
    body = "\n".join(f"line {i}" for i in range(1, 41)) + "\n\n-----Original Message-----\nold"
    write_eml(
        mail_root,
        "Inbox/long.eml",
        eml_bytes(message_id="<long@x>", subject="Long", body=body.encode()),
        mtime=FixedClock().now() - timedelta(hours=1),
    )
    container.mail_ingest().run()
    url = next(
        u
        for u, s in re.findall(
            r'<a href="(/mails/threads/[\w-]+)">([^<]+)</a>', ok(client, "/mails")
        )
        if s == "Long"
    )
    [mail_id] = re.findall(r'id="mail-([\w-]+)"', ok(client, url))

    html = ok(client, f"/mails/{mail_id}/body")

    assert '<details class="body-box" open>' in html
    assert "나머지 20줄 펼치기" in html
    assert "이전 메일 인용 2줄 펼치기" in html
    head = html.split('<details class="body-more">')[0]
    assert "line 20" in head and "line 21" not in head  # 21줄부터는 접힌 쪽
    assert "<script" not in html  # CSP — 접기는 details 로만


def test_첨부_목록(container: Container, client: TestClient) -> None:
    container.mail_ingest().run()
    url = [u for u in re.findall(r'href="(/mails/threads/[\w-]+)"', ok(client, "/mails"))][1]

    html = ok(client, url)

    assert "견적서.pdf" in html and "logo.png" not in html  # 본문 그림은 목록에서 뺀다


def test_원문이_사라지면_본문_자리에_알림(
    container: Container, client: TestClient, mail_root: Path
) -> None:
    container.mail_ingest().run()
    url = re.findall(r'href="(/mails/threads/[\w-]+)"', ok(client, "/mails"))[0]
    first_id = re.findall(r'id="mail-([\w-]+)"', ok(client, url))[0]
    (mail_root / "Inbox" / "q.eml").unlink()

    assert "원문 파일이 없습니다" in ok(client, f"/mails/{first_id}/body")
    assert client.get(f"/mails/{first_id}/original").status_code == 404


def csrf(client: TestClient) -> str:
    html = ok(client, "/mails")
    match = re.search(
        r'&#34;X-CSRF-Token&#34;: &#34;([\w-]+)&#34;|"X-CSRF-Token": "([\w-]+)"', html
    )
    assert match
    return match.group(1) or match.group(2)


def test_분류_표시와_프로젝트·미분류_필터(container: Container, client: TestClient) -> None:
    org = container.organizations().create(
        OrganizationDraft(name="고객사", domains="client.example")
    )
    container.organizations().create(OrganizationDraft(name="협력사", domains="partner.example"))
    stt = container.projects().create(ProjectDraft(code="STT", name="음성인식", org_id=org.id))
    container.mail_ingest().run()

    html = ok(client, "/mails")
    assert html.count("분류 전</span>") == 3  # 아직 분류 안 함

    res = client.post("/mails/classify", headers={"x-csrf-token": csrf(client)})
    assert res.status_code == 200
    assert "분류: 스레드 3 · 프로젝트 2 · 미분류 1 (저신뢰 0)" in res.text
    assert res.headers["HX-Retarget"] == "#flash"

    html = ok(client, "/mails")
    assert html.count(f'href="/mails?project={stt.id}"') == 2  # 고객사 자동 도메인
    assert "미분류</span>" in html  # 협력사 메일: 업무인데 프로젝트 없음
    assert f'<option value="{stt.id}" >음성인식</option>' in html

    assert subjects(ok(client, f"/mails?project={stt.id}")) == [
        "Re: STT 연동 문의",
        "프로젝트 회의",
    ]
    assert subjects(ok(client, "/mails?unclassified=1")) == ["지난 회의록"]
    assert f"project={stt.id}" in ok(client, f"/mails?project={stt.id}&page=1")

    thread_url = re.findall(r'href="(/mails/threads/[\w-]+)"', html)[0]
    detail = ok(client, thread_url)
    assert "분류 근거 — 업무 · 규칙 · 음성인식" in detail
    assert "도메인 client.example +3" in detail


def test_다시_분류는_CSRF_토큰이_필요하다(client: TestClient) -> None:
    ok(client, "/mails")

    assert client.post("/mails/classify").status_code == 403


@pytest.fixture
def classified(container: Container) -> tuple[str, str]:
    """고객사(client.example) = STT 프로젝트, 협력사 메일 1스레드는 미분류. (stt id, crm id)"""
    orgs = container.organizations()
    org = orgs.create(OrganizationDraft(name="고객사", domains="client.example"))
    orgs.create(OrganizationDraft(name="협력사", domains="partner.example"))
    stt = container.projects().create(ProjectDraft(code="STT", name="음성인식", org_id=org.id))
    crm = container.projects().create(ProjectDraft(code="CRM", name="회의록 정리"))
    container.traits().add(crm.id, "keyword", "회의록")
    container.mail_ingest().run()
    container.mail_classify().run()
    return stt.id, crm.id


def test_미분류함에서_후보를_눌러_지정하면_그_줄이_빠진다(
    client: TestClient, classified: tuple[str, str]
) -> None:
    _, crm = classified
    assert "미분류함 <span" in ok(client, "/mails")  # 개수 배지

    html = ok(client, "/mails/unclassified")
    assert subjects(html) == ["지난 회의록"]
    assert "→ 회의록 정리" in html  # 규칙 후보(키워드 2점, 저신뢰)
    assert "저신뢰" in html
    tid = re.findall(r'id="row-([\w-]+)"', html)[0]

    res = client.post(
        f"/mails/threads/{tid}/assign",
        data={"project": crm, "inbox": "1"},
        headers={"x-csrf-token": csrf(client)},
    )

    assert (res.status_code, res.text) == (200, "")  # 빈 응답 → 그 줄이 사라짐
    assert "미분류 메일이 없습니다" in ok(client, "/mails/unclassified")
    detail = ok(client, f"/mails/threads/{tid}")
    assert "✋ 회의록 정리" in detail and "수동 지정" in detail
    assert "지정 해제 (규칙으로)" in detail


def test_스레드_화면에서_업무_아님·해제(client: TestClient, classified: tuple[str, str]) -> None:
    tid = re.findall(r'id="row-([\w-]+)"', ok(client, "/mails/unclassified"))[0]
    token = csrf(client)

    res = client.post(f"/mails/threads/{tid}/not-work", headers={"x-csrf-token": token})
    assert res.headers["HX-Redirect"] == f"/mails/threads/{tid}"
    assert "✋ 업무 아님" in ok(client, f"/mails/threads/{tid}")
    assert subjects(ok(client, "/mails?unclassified=1")) == []

    client.post(f"/mails/threads/{tid}/unassign", headers={"x-csrf-token": token})
    assert subjects(ok(client, "/mails?unclassified=1")) == ["지난 회의록"]


def test_지정_오류는_알림으로(client: TestClient, classified: tuple[str, str]) -> None:
    tid = re.findall(r'id="row-([\w-]+)"', ok(client, "/mails/unclassified"))[0]
    token = csrf(client)

    empty = client.post(
        f"/mails/threads/{tid}/assign", data={"project": ""}, headers={"x-csrf-token": token}
    )
    missing = client.post(
        "/mails/threads/nope/not-work", data={"inbox": "1"}, headers={"x-csrf-token": token}
    )

    assert empty.headers["HX-Retarget"] == "#flash" and "프로젝트를 고르세요" in empty.text
    assert "스레드를 찾을 수 없습니다" in missing.text
    assert client.post(f"/mails/threads/{tid}/not-work").status_code == 403  # CSRF


def test_없는_스레드는_404(client: TestClient) -> None:
    assert client.get("/mails/threads/nope").status_code == 404
    assert client.get("/mails/nope/body").status_code == 404


# ---------------------------------------------------------------- 처리 기록 (ADR 0013)


def thread_id_of(html: str, subject: str) -> str:
    match = re.search(rf'<a href="/mails/threads/([\w-]+)">{re.escape(subject)}</a>', html)
    assert match, subject
    return match.group(1)


def mail_ids(html: str) -> list[str]:
    return re.findall(r'id="mail-([\w-]+)"', html)


def test_받은_메일마다_처리를_기록하고_새_메일이_오면_그_메일만_응답_대기(
    container: Container, client: TestClient, mail_root: Path
) -> None:
    container.mail_ingest().run()
    tid = thread_id_of(ok(client, "/mails"), "프로젝트 회의")
    assert subjects(ok(client, "/mails?status=waiting")) == ["프로젝트 회의", "지난 회의록"]
    [first] = mail_ids(ok(client, f"/mails/threads/{tid}"))
    token = csrf(client)

    res = client.post(
        f"/mails/{first}/handling",
        data={"status": "done", "method": "portal_reply", "note": "포털로 견적 회신"},
        headers={"x-csrf-token": token},
    )

    assert res.headers["HX-Redirect"] == f"/mails/threads/{tid}#mail-{first}"
    detail = ok(client, f"/mails/threads/{tid}")
    assert "포털 회신 · " in detail and "포털로 견적 회신" in detail
    assert "처리 이력 (1)" in detail
    assert subjects(ok(client, "/mails?status=done")) == ["프로젝트 회의"]
    assert subjects(ok(client, "/mails?status=waiting")) == ["지난 회의록"]

    clock = container.clock()
    assert isinstance(clock, FixedClock)
    clock.advance(minutes=30)
    write_eml(
        mail_root,
        "Inbox/again.eml",
        eml_bytes(
            message_id="<m2@client.example>",
            subject="Re: " + b_word("프로젝트 회의"),
            date="Thu, 03 Dec 2026 18:20:00 +0900",
            extra=b"In-Reply-To: <m1@client.example>",
        ),
        mtime=clock.now() - timedelta(minutes=1),  # 수집은 쓰기가 끝난(30초 지난) 파일만
    )
    container.mail_ingest().run()

    assert subjects(ok(client, "/mails?status=waiting")) == ["Re: 프로젝트 회의", "지난 회의록"]
    detail = ok(client, f"/mails/threads/{tid}")
    first_again, second = mail_ids(detail)
    assert first_again == first
    assert "포털로 견적 회신" in detail  # 앞 메일의 완료 기록은 그대로
    cards = detail.split('id="mail-')[1:]
    waiting = '<span class="badge badge-waiting">응답 대기</span>'
    assert waiting not in cards[0] and "badge-done" in cards[0]  # 앞 메일은 완료 그대로
    assert waiting in cards[1]  # 새 메일만 응답 대기

    client.post(
        f"/mails/{second}/handling",
        data={"status": "reviewing", "note": "담당자 확인 중"},
        headers={"x-csrf-token": token},
    )
    assert subjects(ok(client, "/mails?status=reviewing")) == ["Re: 프로젝트 회의"]
    res = client.get(f"/mails/{second}/thread", follow_redirects=False)
    assert res.headers["location"] == f"/mails/threads/{tid}#mail-{second}"  # 변경 이력 링크


def test_처리_기록_오류는_알림으로(container: Container, client: TestClient) -> None:
    container.mail_ingest().run()
    html = ok(client, "/mails")
    tid = thread_id_of(html, "프로젝트 회의")
    [received] = mail_ids(ok(client, f"/mails/threads/{tid}"))
    sent = mail_ids(ok(client, f"/mails/threads/{thread_id_of(html, 'Re: STT 연동 문의')}"))[1]
    token = csrf(client)

    def post(data: dict[str, str], mail_id: str = received) -> str:
        res = client.post(f"/mails/{mail_id}/handling", data=data, headers={"x-csrf-token": token})
        assert res.headers.get("HX-Retarget") == "#flash"
        return res.text

    assert "어떻게 처리했는지 고르세요" in post({"status": "done"})
    assert "메모에 처리 내용을 적으세요" in post({"status": "done", "method": "other"})
    assert "처리 상태를 고르세요" in post({"status": "finished"})
    assert "메일을 찾을 수 없습니다" in post({"status": "reviewing"}, mail_id="nope")
    assert "받은 메일에만" in post({"status": "reviewing"}, mail_id=sent)
    assert client.post(f"/mails/{received}/handling").status_code == 403  # CSRF
    assert "처리 이력" not in ok(client, f"/mails/threads/{tid}")
