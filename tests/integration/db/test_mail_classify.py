"""규칙 분류 서비스 — 임시 SQLite + 가짜 eml 폴더. 규칙은 화면과 같은 서비스로 등록한다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.adapters.mail.eml_dir import EmlDirSource
from dpm.core.errors import NotFoundError
from dpm.domain.classification import MailCategory, Verdict, Weights
from dpm.domain.contacts import ContactDraft
from dpm.domain.errors import InvalidInputError, InvalidStateError
from dpm.domain.mail_query import MailFilter
from dpm.domain.organizations import OrganizationDraft
from dpm.domain.projects import ProjectDraft
from dpm.services.contacts import ContactService
from dpm.services.mail_classify import MailClassifyService
from dpm.services.mail_ingest import AccountSource, MailIngestService
from dpm.services.mail_query import MailQueryService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.projects import ProjectService
from dpm.services.traits import ProjectTraitService
from tests.fakes.clock import FixedClock
from tests.fakes.eml import b_word, eml_bytes, write_eml

ME = "me@us.example"


@dataclass
class World:
    root: Path
    clock: FixedClock
    uow_factory: SqlAlchemyUnitOfWorkFactory
    stt: str
    crm: str

    def put(self, ref: str, *, minutes: int = 10, **kw: str) -> None:
        when = self.clock.now() - timedelta(minutes=minutes)
        write_eml(self.root, ref, eml_bytes(**kw), mtime=when)

    def ingest(self) -> None:
        source = AccountSource(EmlDirSource("회사", self.root), initial_days=30)
        svc = MailIngestService(self.uow_factory, self.clock, [source], my_addresses=lambda: {ME})
        [report] = svc.run()
        assert report.ok

    def classify(self, weights: Weights | None = None) -> MailClassifyService:
        return MailClassifyService(
            self.uow_factory, self.clock, weights or Weights(), my_addresses=lambda: [ME]
        )

    def query(self) -> MailQueryService:
        return MailQueryService(self.uow_factory, self.clock, [])

    def thread_of(self, message_id: str) -> str:
        with self.uow_factory() as uow:
            mails = uow.mails.latest(100)
        return next(m.thread_id for m in mails if message_id.strip("<>") in m.message_id)


@pytest.fixture
def world(tmp_path: Path, uow_factory: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> World:
    orgs = OrganizationService(uow_factory, clock)
    kwater = orgs.create(OrganizationDraft(name="K-water", domains="kwater.or.kr"))
    orgs.create(OrganizationDraft(name="우리회사", kind="internal", domains="us.example"))
    projects = ProjectService(uow_factory, clock)
    stt = projects.create(ProjectDraft(code="STT", name="음성인식", org_id=kwater.id))
    crm = projects.create(ProjectDraft(code="CRM", name="CRM 구축"))
    kim = ContactService(uow_factory, clock).create(
        ContactDraft(name="김과장", emails="kim@kwater.or.kr", org_id=kwater.id)
    )
    ProjectMemberService(uow_factory, clock).add(stt.id, kim.id)
    ProjectTraitService(uow_factory, clock).add(crm.id, "keyword", "CRM")
    w = World(tmp_path / "MailBackup", clock, uow_factory, stt.id, crm.id)
    w.put("Inbox/a.eml", message_id="<a@x>", sender="Kim <kim@kwater.or.kr>")  # 자동 도메인+멤버
    w.put("Inbox/b.eml", message_id="<b@x>", sender="news@shop.example", subject="소식")
    w.put(
        "Inbox/c.eml",
        message_id="<c@x>",
        sender="Lee <lee@us.example>",
        subject=b_word("CRM 문의"),  # 키워드 2 → 저신뢰, 동료 메일이라 업무
    )
    w.ingest()
    return w


def test_분류하고_결과를_저장한다(world: World) -> None:
    report = world.classify().run()

    assert (report.threads, report.assigned, report.unclassified, report.ambiguous) == (3, 1, 1, 1)
    q = world.query()
    t = q.thread(world.thread_of("<a@x>"))
    assert t.classification is not None
    assert (t.classification.project_id, t.classification.verdict) == (world.stt, Verdict.RULE)
    [mc] = t.mail_classes.values()
    assert mc.candidates[0].reasons == ("도메인 kwater.or.kr +3", "참여자 kim@kwater.or.kr +1")
    other = q.thread(world.thread_of("<b@x>")).classification
    assert other is not None and other.category is MailCategory.OTHER


def test_목록_필터(world: World) -> None:
    world.classify().run()
    q = world.query()

    def subjects(flt: MailFilter) -> list[str]:
        return [s.subject for s in q.threads(flt).items]

    assert subjects(MailFilter(project=world.stt)) == ["프로젝트 회의"]
    assert subjects(MailFilter(unclassified=True)) == ["CRM 문의"]
    assert all(s.classification for s in q.threads(MailFilter()).items)


def test_바뀐_것만_다시_분류한다(world: World) -> None:
    svc = world.classify()
    svc.run()

    assert svc.run().threads == 0  # 그대로면 아무것도 안 함

    world.put(
        "Inbox/a2.eml",
        message_id="<a2@x>",
        subject="Re: " + b_word("프로젝트 회의"),
        extra=b"In-Reply-To: <a@x>",
        minutes=5,  # 이어받기 위치보다 나중에 생긴 파일
    )
    world.ingest()
    assert svc.run().threads == 1  # 메일이 늘어난 스레드만

    ProjectTraitService(world.uow_factory, world.clock).add(world.crm, "keyword", "문의")
    report = svc.run()  # 규칙이 바뀌면 전부
    assert (report.threads, report.assigned, report.unclassified) == (3, 2, 0)


def test_가중치_설정이_바뀌면_다시_분류된다(world: World) -> None:
    world.classify().run()

    report = world.classify(Weights(keyword_subject=3)).run()

    assert (report.threads, report.assigned) == (3, 2)


def test_전부_다시(world: World) -> None:
    svc = world.classify()
    svc.run()

    assert svc.run(everything=True).threads == 3


def test_보관한_프로젝트는_규칙에서_빠진다(world: World) -> None:
    ProjectService(world.uow_factory, world.clock).archive(world.crm)

    rules = world.classify().rules()

    assert [p.project_id for p in rules.projects] == [world.stt]
    assert rules.projects[0].domains == ("kwater.or.kr",)  # 고객사 자동 도메인
    assert rules.projects[0].participants == ("kim@kwater.or.kr",)
    assert rules.work_domains == {"kwater.or.kr", "us.example"}


# ---------------------------------------------------------------- 수동 지정 (2-7)


def test_미분류함과_빠른_지정_후보(world: World) -> None:
    world.classify().run()
    q = world.query()

    page = q.unclassified()

    assert q.unclassified_count() == 1
    [item] = page.items
    assert item.subject == "CRM 문의"
    assert item.candidate_projects() == [(world.crm, 2.0)]


def test_지정하면_바로_반영되고_전부_다시_분류해도_남는다(world: World) -> None:
    svc = world.classify()
    svc.run()
    tid = world.thread_of("<c@x>")

    result = svc.assign(tid, world.crm)

    assert (result.project_id, result.verdict, result.category) == (
        world.crm,
        Verdict.MANUAL,
        MailCategory.WORK,
    )
    assert world.query().unclassified_count() == 0
    assert svc.run().threads == 0  # 지정한 스레드는 이미 최신
    svc.run(everything=True)
    t = world.query().thread(tid).classification
    assert t is not None and (t.project_id, t.verdict) == (world.crm, Verdict.MANUAL)


def test_규칙_결과를_사람이_바꿀_수_있다(world: World) -> None:
    svc = world.classify()
    svc.run()
    tid = world.thread_of("<a@x>")  # 규칙으로 STT

    svc.assign(tid, world.crm)
    ProjectTraitService(world.uow_factory, world.clock).add(world.stt, "keyword", "회의")
    svc.run()  # 규칙이 바뀌어 다시 분류해도

    t = world.query().thread(tid).classification
    assert t is not None and t.project_id == world.crm


def test_업무_아님과_지정_해제(world: World) -> None:
    svc = world.classify()
    svc.run()
    tid = world.thread_of("<c@x>")

    marked = svc.mark_not_work(tid)
    assert (marked.category, marked.project_id, marked.verdict) == (
        MailCategory.OTHER,
        None,
        Verdict.MANUAL,
    )
    assert world.query().unclassified_count() == 0

    back = svc.unassign(tid)
    assert (back.verdict, back.unclassified) == (Verdict.AMBIGUOUS, True)  # 규칙 결과로


def test_지정_검사(world: World) -> None:
    svc = world.classify()
    svc.run()
    tid = world.thread_of("<c@x>")

    with pytest.raises(InvalidInputError, match="프로젝트를 고르세요"):
        svc.assign(tid, " ")
    with pytest.raises(NotFoundError, match="프로젝트를 찾을 수 없습니다"):
        svc.assign(tid, "nope")
    with pytest.raises(NotFoundError, match="스레드를 찾을 수 없습니다"):
        svc.assign("nope", world.crm)
    ProjectService(world.uow_factory, world.clock).archive(world.crm)
    with pytest.raises(InvalidStateError, match="보관된 프로젝트"):
        svc.assign(tid, world.crm)


def test_한_번에_정한_수만큼만(world: World) -> None:
    svc = MailClassifyService(
        world.uow_factory,
        world.clock,
        Weights(),
        my_addresses=lambda: [ME],
        batch_size=1,
        max_batches=2,
    )

    first = svc.run()
    assert (first.threads, first.more) == (2, True)
    assert "다음 실행" in first.summary()
    assert svc.run().threads == 1
