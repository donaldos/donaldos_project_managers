"""내보내기·가져오기 e2e — 실제 SQLite 두 개 사이에서 웹 화면으로 옮기기, 그리고 CLI."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from dpm.bootstrap import Container
from dpm.cli import app
from dpm.core.config import PathsConfig, Settings
from dpm.domain.contacts import ContactDraft
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft
from tests.e2e.test_web_members import BASE_URL, Browser
from tests.fakes.clock import FixedClock

MakeContainer = Callable[[str], Container]


@pytest.fixture
def make(tmp_path: Path) -> Iterator[MakeContainer]:
    made: list[Container] = []

    def factory(name: str) -> Container:
        settings = Settings(paths=PathsConfig(data_dir=tmp_path / name))
        container = Container(settings=settings, clock=FixedClock())
        made.append(container)
        return container

    yield factory
    for c in made:
        c.close()


def populate(c: Container, *, contacts: int = 1) -> None:
    org = c.organizations().create(
        OrganizationDraft(name="고객", kind="customer", domains="client.com")
    )
    for i in range(contacts):
        c.contacts().create(
            ContactDraft(name=f"담당{i}", emails=f"p{i}@client.com", note="메모 " * 50)
        )
    p = c.projects().create(ProjectDraft(code="KW", name="수자원", org_id=org.id))
    c.members().add(p.id, "p0@client.com", "pm")
    c.traits().add(p.id, "keyword", "콜봇")


def test_웹_내보내기_파일로_다른_DB_에_가져온다(make: MakeContainer) -> None:
    source = make("a")
    populate(source, contacts=300)  # 폼 값이 64KB 를 넘는 파일
    with TestClient(source.web_app(), base_url=BASE_URL) as client:
        assert "/transfer/export.json" in client.get("/transfer").text
        res = client.get("/transfer/export.json")
    assert res.status_code == 200
    assert res.headers["content-disposition"].startswith('attachment; filename="dpm-export-')
    text = res.text
    assert len(text.encode()) > 64 * 1024 and json.loads(text)["format"] == "dpm-export"

    target = make("b")
    with TestClient(target.web_app(), base_url=BASE_URL) as client:
        browser = Browser(client)
        preview = browser.post("/transfer/preview", {"content": text, "filename": "x.json"})
        assert preview.status_code == 200
        assert "미리 보기 — x.json" in preview.text and "302개 추가하기" in preview.text
        assert target.projects().find() == []  # 아직 저장 안 됨

        done = browser.post("/transfer/import", {"content": text, "filename": "x.json"})
        assert "가져왔습니다 — 302개 추가" in done.text
        assert "KW" in browser.get("/projects")

        again = browser.post("/transfer/preview", {"content": text})
        assert "새로 추가할 항목이 없습니다" in again.text

    kw = target.projects().find()[0]
    assert [m.role.value for m in target.members().of_project(kw.id)] == ["pm"]


def test_웹_가져오기_오류_표시(make: MakeContainer) -> None:
    with TestClient(make("a").web_app(), base_url=BASE_URL) as client:
        browser = Browser(client)
        res = browser.post("/transfer/preview", {"content": "아무 글"})
        assert "alert-error" in res.text and "내보낸 JSON 또는 CSV 가 아닙니다" in res.text

        bad = "이름,이메일,소속,직책,전화,메모,보관\n가,잘못된주소,,,,,\n"
        res = browser.post("/transfer/import", {"content": bad})
        assert "오류 1건" in res.text and "가져왔습니다" not in res.text


def test_CSV_내려받기는_엑셀용_BOM(make: MakeContainer) -> None:
    c = make("a")
    populate(c)
    with TestClient(c.web_app(), base_url=BASE_URL) as client:
        res = client.get("/transfer/contacts.csv")
    assert res.headers["content-type"].startswith("text/csv")
    assert res.content.startswith("﻿이름,이메일".encode())


def test_CLI_export_import(make: MakeContainer, tmp_path: Path) -> None:
    runner = CliRunner()
    populate(make("a"))
    out = tmp_path / "out"
    out.mkdir()

    result = runner.invoke(app, ["export", "-o", str(out)], obj=make("a"))
    assert result.exit_code == 0, result.output
    (exported,) = out.glob("dpm-export-*.json")

    result = runner.invoke(app, ["import", str(exported)], input="n\n", obj=make("b"))
    assert "추가 1" in result.output and "취소함" in result.output

    result = runner.invoke(app, ["import", str(exported), "--yes"], obj=make("b"))
    assert result.exit_code == 0, result.output
    assert "가져옴: 3개 추가" in result.output  # 조직·담당자·프로젝트 (프로필은 저장 전이라 없음)
    assert [p.code for p in make("b").projects().find()] == ["KW"]

    bad = tmp_path / "bad.csv"
    bad.write_text("아무,글\n", encoding="utf-8")
    result = runner.invoke(app, ["import", str(bad), "--yes"], obj=make("b"))
    assert result.exit_code != 0 and "CSV 첫 줄" in result.output

    result = runner.invoke(app, ["export", "-f", "xml"], obj=make("a"))
    assert result.exit_code != 0
