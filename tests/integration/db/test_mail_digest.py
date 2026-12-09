"""받은 메일 AI 정리 서비스 (ADR 0014) — 임시 SQLite + 가짜 LLM. 실제 API 는 부르지 않는다."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import AIError, NotFoundError
from dpm.domain.errors import InvalidStateError
from dpm.domain.mail_digest import DigestError
from dpm.domain.mail_query import MailBody
from dpm.domain.profile import Profile
from dpm.services.mail_digest import MailDigestService
from tests.fakes.clock import FixedClock
from tests.fakes.llm import FakeLLM
from tests.integration.db.test_mail_find_threads import mail, seed

T0 = datetime(2026, 12, 2, 9, tzinfo=UTC)
BODY = "금요일까지 수정 견적 부탁드립니다."


def service(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
    clock: FixedClock,
    llm: FakeLLM | None,
    *,
    send_body: bool = True,
    accounts: tuple[str, ...] = ("회사",),
    budget: float = 1.0,
    bodies: list[str] | None = None,
) -> MailDigestService:
    def body(mail_id: str) -> MailBody:
        if bodies is not None:
            bodies.append(mail_id)
        return MailBody(BODY)

    return MailDigestService(
        uow_factory,
        clock,
        llm,
        body=body,
        me=lambda: Profile(name="나", emails=("me@us.example",)),
        model="claude-sonnet-5-5",
        send_body=send_body,
        ai_accounts=accounts,
        daily_budget_usd=budget,
        tz=ZoneInfo("Asia/Seoul"),
    )


@pytest.fixture
def seeded(uow_factory: SqlAlchemyUnitOfWorkFactory) -> SqlAlchemyUnitOfWorkFactory:
    seed(uow_factory, mail("q", "t1", T0), mail("r", "t1", T0, out=True))
    return uow_factory


def test_정리하고_저장한다(seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock) -> None:
    llm = FakeLLM()
    svc = service(seeded, clock, llm)

    digest, thread_id = svc.digest("m-q")

    assert thread_id == "t1"
    assert digest.headline == "견적서 수정 요청" and digest.used_body
    [call] = llm.calls
    assert BODY in call["prompt"] and call["model"] == "claude-sonnet-5-5"
    assert svc.of_thread("t1") == {"m-q": digest}
    assert svc.spent_today() == pytest.approx((1_000 * 2 + 500 * 10) / 1_000_000)


def test_입력이_같으면_다시_부르지_않고_force_면_다시(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm = FakeLLM()
    svc = service(seeded, clock, llm)
    first, _ = svc.digest("m-q")

    assert svc.digest("m-q")[0] == first
    assert len(llm.calls) == 1

    llm.data = {**llm.data, "headline": "다시"}
    clock.advance(minutes=5)
    again, _ = svc.digest("m-q", force=True)
    assert again.headline == "다시" and len(llm.calls) == 2
    assert svc.of_thread("t1")["m-q"].headline == "다시"


def test_본문을_보내지_않으면_원문을_읽지_않는다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    llm, read = FakeLLM(), []
    svc = service(seeded, clock, llm, send_body=False, bodies=read)

    digest, _ = svc.digest("m-q")

    assert read == [] and not digest.used_body
    assert BODY not in llm.calls[0]["prompt"]


def test_보낸_메일·없는_메일·꺼진_AI·꺼진_계정(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    with pytest.raises(InvalidStateError, match="받은 메일"):
        service(seeded, clock, FakeLLM()).digest("m-r")
    with pytest.raises(NotFoundError):
        service(seeded, clock, FakeLLM()).digest("없음")

    off = service(seeded, clock, None)
    assert off.blocked_reason("회사") is not None
    with pytest.raises(InvalidStateError, match="꺼져"):
        off.digest("m-q")

    other = service(seeded, clock, FakeLLM(), accounts=("다른계정",))
    assert "ai = false" in (other.blocked_reason("회사") or "")
    with pytest.raises(InvalidStateError):
        other.digest("m-q")


def test_하루_예산을_넘으면_부르지_않고_다음날은_다시(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    seed(seeded, mail("q2", "t2", T0))
    llm = FakeLLM(input_tokens=1_000_000)  # 한 번에 2달러
    svc = service(seeded, clock, llm, budget=1.0)
    svc.digest("m-q")

    with pytest.raises(InvalidStateError, match="예산"):
        svc.digest("m-q2")
    assert len(llm.calls) == 1

    clock.advance(days=1)
    svc.digest("m-q2")
    assert len(llm.calls) == 2


def test_AI_오류는_그대로_올리고_아무것도_저장하지_않는다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    svc = service(seeded, clock, FakeLLM(error="요청 한도를 넘었습니다"))

    with pytest.raises(AIError, match="한도"):
        svc.digest("m-q")
    assert svc.of_thread("t1") == {}
    assert svc.spent_today() == 0


def test_형식이_틀린_응답은_비용만_남긴다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock
) -> None:
    svc = service(seeded, clock, FakeLLM(data={"headline": "", "summary": ""}))

    with pytest.raises(DigestError):
        svc.digest("m-q")
    assert svc.of_thread("t1") == {}
    assert svc.spent_today() > 0


def test_메일을_지우면_정리도_지워진다(
    seeded: SqlAlchemyUnitOfWorkFactory, clock: FixedClock, engine: Engine
) -> None:
    service(seeded, clock, FakeLLM()).digest("m-q")
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM mails WHERE id = 'm-q'"))
        left = conn.execute(text("SELECT COUNT(*) FROM mail_digests")).scalar()

    assert left == 0  # ON DELETE CASCADE
