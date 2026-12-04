"""TransferService — JSON 으로 그대로 복원, 추가만 하는 가져오기, 미리 보기, 오류 시 무저장."""

from __future__ import annotations

import json
from typing import Any

import pytest

from dpm.domain.contacts import ContactDraft
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.profile import Profile, ProfileDraft
from dpm.domain.projects import ProjectDraft
from dpm.domain.traits import TraitKind
from dpm.services.contacts import ContactService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.profile import ProfileService
from dpm.services.projects import ProjectService
from dpm.services.traits import ProjectTraitService
from dpm.services.transfer import TransferService
from tests.fakes.clock import FixedClock
from tests.fakes.uow import MemoryUnitOfWorkFactory


class World:
    def __init__(self) -> None:
        self.uow = MemoryUnitOfWorkFactory()
        clock = FixedClock()
        self.orgs = OrganizationService(self.uow, clock)
        self.contacts = ContactService(self.uow, clock)
        self.projects = ProjectService(self.uow, clock)
        self.members = ProjectMemberService(self.uow, clock)
        self.traits = ProjectTraitService(self.uow, clock)
        self.profile = ProfileService(self.uow, clock, seed=Profile())
        self.transfer = TransferService(self.uow, clock, app_version="test")

    def populate(self) -> None:
        org = self.orgs.create(
            OrganizationDraft(name="고객", kind="customer", domains="client.com")
        )
        old = self.orgs.create(OrganizationDraft(name="옛회사", kind="partner", domains="old.com"))
        self.orgs.archive(old.id)
        kim = self.contacts.create(
            ContactDraft(name="김고객", emails="kim@client.com", org_id=org.id, title="과장")
        )
        nomail = self.contacts.create(ContactDraft(name="메일없음", phone="010-1234"))
        p = self.projects.create(
            ProjectDraft(
                code="KW",
                name="수자원",
                org_id=org.id,
                status="waiting",
                priority="high",
                start_date="2026-01-01",
                description="줄1\n줄2",
                notion_url="https://www.notion.so/KW-01",
            )
        )
        q = self.projects.create(ProjectDraft(code="OLD", name="옛 프로젝트"))
        self.projects.archive(q.id)
        self.members.add(p.id, kim.id, "customer")
        self.members.add(p.id, nomail.id, "pm")
        self.traits.add(p.id, "keyword", "콜봇, AICC")
        self.traits.add(p.id, "subject", r"\[KW\]")
        self.profile.save(ProfileDraft(name="나", emails="me@us.com", signature="드림"))


def without_time(text: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(text)
    data.pop("exported_at")
    return data


@pytest.fixture
def source() -> World:
    w = World()
    w.populate()
    return w


def test_내보낸_JSON_으로_빈_곳에_그대로_복원된다(source: World) -> None:
    text = source.transfer.export("json")
    target = World()

    report = target.transfer.apply(text)

    assert report.ok and report.applied
    assert report.summary() == {
        "조직": (2, 0),
        "담당자": (2, 0),
        "프로젝트": (2, 0),
        "내 프로필": (1, 0),
    }
    assert without_time(target.transfer.export("json")) == without_time(text)
    kw = target.projects.find(archived=None)[0]
    assert target.traits.of_project(kw.id).values(TraitKind.KEYWORD) == ["콜봇", "AICC"]
    assert [p.code for p in target.projects.find(archived=True)] == ["OLD"]


def test_다시_가져오면_모두_이미_있음(source: World) -> None:
    text = source.transfer.export("json")

    report = source.transfer.apply(text)

    assert report.ok and report.created == 0 and report.existing == 7
    profile_line = next(line for line in report.lines if line.entity == "내 프로필")
    assert "유지" in profile_line.detail


def test_미리_보기는_저장하지_않는다(source: World) -> None:
    target = World()

    report = target.transfer.preview(source.transfer.export("json"))

    assert report.created == 7 and not report.applied
    assert target.uow.store.commits == 0
    assert target.projects.find(archived=None) == []


def test_오류가_하나라도_있으면_아무것도_저장하지_않는다(source: World) -> None:
    data = json.loads(source.transfer.export("json"))
    data["contacts"][0]["emails"] = ["잘못된주소"]
    target = World()

    report = target.transfer.apply(json.dumps(data))

    assert not report.ok and not report.applied
    assert any("담당자 '김고객'" in e and "이메일 형식" in e for e in report.errors)
    assert target.uow.store.commits == 0


def test_이름이_같은_조직은_기존_것에_연결한다(source: World) -> None:
    target = World()
    mine = target.orgs.create(OrganizationDraft(name="고객", kind="customer"))

    report = target.transfer.apply(source.transfer.export("json"))

    assert report.summary()["조직"] == (1, 1)
    kim = target.contacts.by_email("kim@client.com")
    assert kim is not None and kim.org_id == mine.id
    assert target.projects.find()[0].org_id == mine.id


def test_코드가_같은_프로젝트는_건너뛰고_멤버·특성도_가져오지_않는다(source: World) -> None:
    target = World()
    mine = target.projects.create(ProjectDraft(code="kw", name="내 것"))

    report = target.transfer.apply(source.transfer.export("json"))

    line = next(x for x in report.lines if x.entity == "프로젝트" and x.name == "kw")
    assert "멤버·특성은 가져오지 않음" in line.detail
    assert target.members.of_project(mine.id) == []
    assert target.projects.get(mine.id).name == "내 것"


def test_담당자_CSV_는_소속_이름으로_조직을_찾거나_만든다(source: World) -> None:
    csv_text = (
        "﻿이름,이메일,소속,직책,전화,메모,보관\r\n"
        "홍길동,hong@new.com; h2@new.com,새회사,부장,,,\r\n"
        "김고객,KIM@client.com,고객,,,,\r\n"
        "보관된분,,고객,,,,Y\r\n"
    )

    report = source.transfer.apply(csv_text)

    assert report.ok, report.errors
    assert [(x.entity, x.name, x.outcome.value) for x in report.lines] == [
        ("조직", "새회사", "created"),
        ("담당자", "홍길동", "created"),
        ("담당자", "김고객", "existing"),
        ("담당자", "보관된분", "created"),
    ]
    hong = source.contacts.by_email("h2@new.com")
    assert hong is not None and hong.emails == ("hong@new.com", "h2@new.com")
    new_org = source.orgs.get(hong.org_id or "")
    assert (new_org.name, new_org.kind.value) == ("새회사", "other")
    assert [c.name for c in source.contacts.find(archived=True)] == ["보관된분"]


def test_프로젝트_CSV_는_화면_이름_진행·상_도_받는다() -> None:
    w = World()
    csv_text = (
        "코드,이름,고객사,유형,상태,중요도,시작일,종료일,설명,보관\n"
        "A-1,에이,,구축,대기,상,2026-01-01,2026-03-31,,\n"
        "B-1,비,,,,,,,,\n"
    )

    assert w.transfer.apply(csv_text).applied
    a, b = w.projects.find()
    assert (a.status.value, a.priority.value, str(a.end_date)) == ("waiting", "high", "2026-03-31")
    assert (b.status.value, b.priority.value) == ("active", "medium")


def test_CSV_로_내보내면_다시_가져올_수_있다(source: World) -> None:
    target = World()

    contacts = target.transfer.apply(source.transfer.export("contacts.csv"))
    projects = target.transfer.apply(source.transfer.export("projects.csv"))

    assert contacts.ok and projects.ok
    assert {c.name for c in target.contacts.find(archived=None)} == {"김고객", "메일없음"}
    assert [p.code for p in target.projects.find(archived=None)] == ["KW", "OLD"]
    assert target.projects.find()[0].notion_url == "https://www.notion.so/KW-01"
    # 같은 CSV 를 다시 가져오면 이메일 없는 담당자도 이름·소속으로 같은 사람으로 본다
    assert target.transfer.apply(source.transfer.export("contacts.csv")).created == 0


def test_형식이_틀린_파일은_InvalidInputError() -> None:
    with pytest.raises(InvalidInputError):
        World().transfer.preview("아무 글")


def test_파일_이름에_현지_시각() -> None:
    names = [World().transfer.export_filename(k) for k in ("json", "contacts.csv")]
    assert names[0].startswith("dpm-export-") and names[0].endswith(".json")
    assert names[1].startswith("dpm-contacts-") and names[1].endswith(".csv")
