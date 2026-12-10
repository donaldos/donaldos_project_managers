"""받은 메일 AI 정리 (ADR 0014) — 요약·요청사항·대응방안·할 일 후보·유의 사항.

- 사람이 버튼을 눌렀을 때만 부른다. 결과는 보여 주기만 하고, 할 일 후보는 제안함에
  검토 대기로 넣는다 (원칙 2, ADR 0015 — Todo 는 사람이 승인할 때 만들어진다).
- 입력(보낸 글 + 모델 + 프롬프트 버전)이 같으면 저장된 정리를 그대로 돌려준다.
  `force` 면 다시 부른다.
- 하루 예산(`[ai] daily_budget_usd`, 이 PC 시간대 0시부터)을 넘으면 부르지 않는다.
- Claude 호출은 트랜잭션 밖에서 한다. 응답을 받으면 정리와 사용량을 한 트랜잭션에 저장한다.
- 본문은 `send_body` 가 켜져 있을 때만 원문에서 읽어 보내고, 저장하지 않는다 (원칙 3).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Collection
from datetime import datetime, tzinfo

from dpm.core.errors import AIError, MailSourceError, NotFoundError
from dpm.domain.ai_usage import AiUsage
from dpm.domain.errors import InvalidStateError
from dpm.domain.mail_digest import (
    FEATURE,
    OUTPUT_SCHEMA,
    SYSTEM_PROMPT,
    DigestError,
    MailDigest,
    build_input,
    parse_digest,
)
from dpm.domain.mail_query import MailBody
from dpm.domain.mail_store import Mail, MailDirection
from dpm.domain.profile import Profile
from dpm.ports.clock import Clock
from dpm.ports.llm import Effort, LLMClient
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.suggestions import sync_digest_suggestions

log = logging.getLogger(__name__)

MAX_TOKENS = 16_000
EFFORT: Effort = "medium"  # 상대 날짜 계산·요청 구분에 생각이 조금 필요하다
AUTO_SCAN = 50  # 자동 정리할 메일을 찾을 때 살펴보는 처리함 메일 수 (최근 것부터)
AUTO_SKIP_KEY = "digest_auto_skip"  # app_meta: 형식 오류로 자동 정리를 그만둔 메일 id 목록
AUTO_SKIP_MAX = 200


class BudgetExceededError(InvalidStateError):
    """오늘 AI 예산을 다 썼다."""


class MailDigestService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        llm: LLMClient | None,
        *,
        body: Callable[[str], MailBody],
        me: Callable[[], Profile],
        model: str,
        send_body: bool,
        ai_accounts: Collection[str],
        daily_budget_usd: float,
        tz: tzinfo,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._llm = llm
        self._body = body
        self._me = me
        self._model = model
        self._send_body = send_body
        self._ai_accounts = frozenset(ai_accounts)
        self._budget = daily_budget_usd
        self._tz = tz

    @property
    def sends_body(self) -> bool:
        return self._send_body

    @property
    def daily_budget(self) -> float:
        return self._budget

    def blocked_reason(self, account: str) -> str | None:
        """이 계정 메일을 정리할 수 없는 이유 (할 수 있으면 None). 화면에서 버튼 대신 보여 준다."""
        if self._llm is None:
            return 'AI 정리가 꺼져 있습니다 — 설정 [ai] 에 enabled = true, provider = "anthropic"'
        if account not in self._ai_accounts:
            return f"계정 '{account}' 은(는) AI 정리를 하지 않도록 설정돼 있습니다 (ai = false)"
        return None

    def of_thread(self, thread_id: str) -> dict[str, MailDigest]:
        with self._uow_factory() as uow:
            return uow.digests.of_thread(thread_id)

    def digest(self, mail_id: str, *, force: bool = False) -> tuple[MailDigest, str]:
        """받은 메일 한 통을 정리한다. (정리, 메일의 스레드 id)."""
        mail = self._mail(mail_id)
        if mail.direction is not MailDirection.IN:
            raise InvalidStateError("AI 정리는 받은 메일에만 합니다")
        reason = self.blocked_reason(mail.account)
        if reason is not None or self._llm is None:
            raise InvalidStateError(reason or "AI 정리가 꺼져 있습니다")

        text = self._body(mail_id).text if self._send_body else None
        me = self._me()
        inp = build_input(mail, text, me_name=me.name, me_emails=me.emails, tz=self._tz)
        input_hash = inp.hash(self._model)
        with self._uow_factory() as uow:
            old = uow.digests.get(mail_id)
            if old is not None and old.input_hash == input_hash and not force:
                return old, mail.thread_id
            spent = uow.ai_usage.cost_since(self._day_start())
        if spent >= self._budget:
            raise BudgetExceededError(
                f"오늘 AI 예산({self._budget:.2f}달러)을 다 썼습니다 (추정 {spent:.2f}달러). "
                "내일 다시 하거나 설정 [ai] daily_budget_usd 를 늘리세요"
            )

        reply = self._llm.json(
            model=self._model,
            system=SYSTEM_PROMPT,
            prompt=inp.text,
            schema=OUTPUT_SCHEMA,
            max_tokens=MAX_TOKENS,
            effort=EFFORT,
        )
        now = self._clock.now()
        usage = AiUsage.of(
            at=now,
            feature=FEATURE,
            model=reply.model,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )
        try:
            digest = parse_digest(
                reply.data,
                mail_id=mail_id,
                model=reply.model,
                input_hash=input_hash,
                used_body=inp.used_body,
                now=now,
            )
        except DigestError:
            self._record_usage(usage)  # 비용은 이미 들었다
            raise
        with self._uow_factory() as uow:
            uow.ai_usage.add(usage)
            uow.digests.save(digest)
            sync_digest_suggestions(uow, digest, now=now)  # 할 일 후보 → 제안함 (4-2)
            uow.commit()
        log.info(
            "메일 AI 정리",
            extra={
                "mail_id": mail_id,
                "model": reply.model,
                "used_body": inp.used_body,
                "cost_usd": round(usage.cost_usd, 4),
            },
        )
        return digest, mail.thread_id

    def auto(self, *, limit: int) -> str:
        """처리함의 정리 안 된 메일을 최근 것부터 limit 통까지 정리한다 (수집 작업 끝에, ADR 0016).

        - 예산을 넘거나 API 오류(키·한도)가 나면 그 자리에서 멈춘다 — 다음 수집 때 다시.
        - 응답 형식이 틀려 실패한 메일은 기억해 두고 다시 자동으로 하지 않는다
          (비용이 계속 나가므로).
          화면의 버튼으로는 언제든 다시 할 수 있다.
        - 원문을 못 읽은 메일은 건너뛴다. 결과는 작업 기록에 남길 한 줄 요약.
        """
        if self._llm is None:
            return ""
        with self._uow_factory() as uow:
            skip = set(json.loads(uow.meta.get(AUTO_SKIP_KEY) or "[]"))
            todo = [
                m.id
                for m, _ in uow.mails.open_mails(limit=AUTO_SCAN)
                if m.account in self._ai_accounts
                and m.id not in skip
                and uow.digests.get(m.id) is None
            ][:limit]
        done, failed, stop = 0, [], ""
        for mail_id in todo:
            try:
                self.digest(mail_id)
                done += 1
            except BudgetExceededError:
                stop = "오늘 예산을 다 씀"
                break
            except AIError as exc:
                stop = str(exc)
                break
            except DigestError:
                failed.append(mail_id)
            except MailSourceError as exc:
                log.warning(
                    "자동 정리: 원문을 못 읽음", extra={"mail_id": mail_id, "error": str(exc)}
                )
        if failed:
            self._remember_skip(failed)
        if not todo:
            return ""
        parts = [f"AI 정리 {done}통"]
        if failed:
            parts.append(f"형식 오류 {len(failed)}통")
        if stop:
            parts.append(f"멈춤: {stop}")
        return " · ".join(parts)

    def _remember_skip(self, mail_ids: list[str]) -> None:
        with self._uow_factory() as uow:
            skip = json.loads(uow.meta.get(AUTO_SKIP_KEY) or "[]")
            skip = (skip + mail_ids)[-AUTO_SKIP_MAX:]
            uow.meta.set(AUTO_SKIP_KEY, json.dumps(skip))
            uow.commit()

    def spent_today(self) -> float:
        with self._uow_factory() as uow:
            return uow.ai_usage.cost_since(self._day_start())

    def _record_usage(self, usage: AiUsage) -> None:
        with self._uow_factory() as uow:
            uow.ai_usage.add(usage)
            uow.commit()

    def _mail(self, mail_id: str) -> Mail:
        with self._uow_factory() as uow:
            try:
                return uow.mails.get(mail_id)
            except LookupError as exc:
                raise NotFoundError("메일을 찾을 수 없습니다") from exc

    def _day_start(self) -> datetime:
        local = self._clock.now().astimezone(self._tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0)
