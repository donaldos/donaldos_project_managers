"""메일 처리함 (ADR 0016) — 처리함에 들어가는 메일 규칙·카드·자동 AI 정리. 가짜 LLM."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.domain.classification import MailCategory, ThreadClassification, Verdict
from dpm.domain.mail_handling import HandlingStatus, MailHandling
from dpm.services.inbox import InboxService
from dpm.services.mail_digest import AUTO_SKIP_KEY
from tests.fakes.clock import FixedClock
from tests.fakes.llm import FakeLLM
from tests.integration.db.test_mail_digest import service
from tests.integration.db.test_mail_find_threads import mail, seed

T0 = datetime(2026, 12, 2, 9, tzinfo=UTC)


def classify(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    thread_id: str,
    category: MailCategory = MailCategory.WORK,
    project_id: str | None = None,
) -> None:
    with uow_factory() as uow:
        uow.classifications.save(
            ThreadClassification(thread_id, category, project_id, Verdict.RULE),
            [],
            rules_hash="h",
            mail_count=1,
            at=T0,
        )
        uow.commit()


def handle(uow_factory: SqlAlchemyUnitOfWorkFactory, mail_id: str, status: str) -> None:
    method = "no_action" if status == "done" else ""
    with uow_factory() as uow:
        uow.handling.save(MailHandling.record(mail_id, status=status, method=method, now=T0))
        uow.commit()


def open_ids(uow_factory: SqlAlchemyUnitOfWorkFactory) -> list[tuple[str, str]]:
    with uow_factory() as uow:
        return [(m.id, s.value) for m, s in uow.mails.open_mails(limit=50)]


@pytest.fixture
def inbox_db(uow_factory: SqlAlchemyUnitOfWorkFactory) -> SqlAlchemyUnitOfWorkFactory:
    h = timedelta(hours=1)
    seed(
        uow_factory,
        mail("a", "t1", T0),  # 대기
        mail("b", "t2", T0 + h),  # 대기 (더 최근)
        mail("c", "t3", T0 + 2 * h),  # 검토 중 → 아래로
        mail("d", "t4", T0 + 3 * h),  # 완료 → 빠짐
        mail("e", "t5", T0),
        mail("e2", "t5", T0 + h, out=True),  # 내가 답함 → 빠짐
        mail("f", "t6", T0 + 4 * h),  # 광고 스레드 → 빠짐
        mail("g", "t7", T0 + 5 * h),  # 분류 전 → 빠짐
        mail("h", "t1", T0 + 6 * h, out=True),  # 보낸 메일 자체는 대상 아님 (a 는 그 전이라 답함)
    )
    for t in ("t1", "t2", "t3", "t4", "t5"):
        classify(uow_factory, t)
    classify(uow_factory, "t6", MailCategory.AD)
    handle(uow_factory, "m-c", "reviewing")
    handle(uow_factory, "m-d", "done")
    return uow_factory


def test_업무_받은_메일_중_대기·검토_중만_대기_먼저_최근부터(
    inbox_db: SqlAlchemyUnitOfWorkFactory,
) -> None:
    assert open_ids(inbox_db) == [("m-b", "waiting"), ("m-c", "reviewing")]
    with inbox_db() as uow:
        assert uow.mails.count_open() == 2
        assert [m.id for m, _ in uow.mails.open_mails(limit=5, mail_id="m-c")] == ["m-c"]
        assert uow.mails.open_mails(limit=5, mail_id="m-d") == []


def test_답한_뒤에도_검토_중으로_남겨_두면_처리함에_있다(
    inbox_db: SqlAlchemyUnitOfWorkFactory,
) -> None:
    handle(inbox_db, "m-a", "reviewing")  # m-a 는 답했지만 직접 검토 중으로 둠

    assert ("m-a", "reviewing") in open_ids(inbox_db)


def test_카드에_상태·프로젝트·정리·할_일_후보(
    inbox_db: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    service(inbox_db, clock, FakeLLM()).digest("m-b")
    inbox = InboxService(inbox_db)

    cards, total = inbox.cards()
    card = inbox.card("m-b")

    assert total == 2 and [c.mail.id for c in cards] == ["m-b", "m-c"]
    assert card is not None and card.status is HandlingStatus.WAITING
    assert card.digest is not None and card.digest.headline == "견적서 수정 요청"
    assert [s.payload["text"] for s in card.pending] == ["견적서 수정"]
    assert not card.decided and card.project_id is None
    assert inbox.card("m-d") is None and inbox.count() == 2


def test_자동_정리는_처리함의_정리_안_된_메일을_한도까지(
    inbox_db: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm = FakeLLM()
    svc = service(inbox_db, clock, llm)

    assert svc.auto(limit=1) == "AI 정리 1통"
    assert svc.auto(limit=5) == "AI 정리 1통"  # 남은 m-c 만
    assert svc.auto(limit=5) == ""  # 다 정리됨 → 할 일 없음
    assert len(llm.calls) == 2


def test_자동_정리는_예산이나_API_오류에서_멈춘다(
    inbox_db: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm = FakeLLM(input_tokens=1_000_000)  # 한 번에 2달러
    assert service(inbox_db, clock, llm, budget=1.0).auto(limit=5) == (
        "AI 정리 1통 · 멈춤: 오늘 예산을 다 씀"
    )

    clock.advance(days=1)
    broken = FakeLLM(error="API 키가 올바르지 않습니다")
    assert service(inbox_db, clock, broken).auto(limit=5) == (
        "AI 정리 0통 · 멈춤: API 키가 올바르지 않습니다"
    )
    assert len(broken.calls) == 1


def test_형식_오류_메일은_기억해_두고_다시_자동으로_하지_않는다(
    inbox_db: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm = FakeLLM(data={"headline": "", "summary": ""})
    svc = service(inbox_db, clock, llm)

    assert svc.auto(limit=5) == "AI 정리 0통 · 형식 오류 2통"
    assert svc.auto(limit=5) == ""
    assert len(llm.calls) == 2
    with inbox_db() as uow:
        assert uow.meta.get(AUTO_SKIP_KEY) is not None


def test_자동_정리는_AI_가_꺼졌거나_꺼진_계정이면_하지_않는다(
    inbox_db: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm = FakeLLM()

    assert service(inbox_db, clock, None).auto(limit=5) == ""
    assert service(inbox_db, clock, llm, accounts=("다른계정",)).auto(limit=5) == ""
    assert llm.calls == []
