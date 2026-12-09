"""Anthropic API 어댑터 (ADR 0008·0014) — 구조화 출력(JSON 스키마)으로 답을 받는다.

- 키는 부를 때마다 keyring 에서 읽는다(`api_key` 콜백). 설정·로그에 남기지 않는다.
- 안전 분류기가 거절하면 서버가 다른 모델로 넘겨 다시 답하게 한다 (server-side fallback, "default").
  실제로 답한 모델은 응답의 model 로 기록한다.
- SDK 예외는 여기서 `AIError` 로 감싼다. 메시지에 키·본문을 넣지 않는다.
- 재시도(429·5xx·연결)는 SDK 가 한다 (max_retries).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

import anthropic
from anthropic.types.beta import BetaTextBlock

from dpm.core.errors import AIError
from dpm.ports.llm import Effort, LLMReply

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
TIMEOUT_S = 180.0
MAX_RETRIES = 2


class AnthropicLLMClient:
    def __init__(self, api_key: Callable[[], str]) -> None:
        self._api_key = api_key
        self._client: anthropic.Anthropic | None = None
        self._client_key = ""

    def json(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: Mapping[str, Any],
        max_tokens: int,
        effort: Effort,
    ) -> LLMReply:
        client = self._get_client()
        try:
            msg = client.beta.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": effort,
                    "format": {"type": "json_schema", "schema": dict(schema)},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise AIError(
                "Anthropic API 키가 올바르지 않습니다 — dpm secret set anthropic 으로 다시 넣으세요"
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise AIError("이 API 키로는 이 모델을 쓸 수 없습니다 (권한 없음)") from exc
        except anthropic.NotFoundError as exc:
            raise AIError(
                f"모델을 찾을 수 없습니다: {model} — 설정 [ai] 의 모델 이름 확인"
            ) from exc
        except anthropic.RateLimitError as exc:
            raise AIError("요청 한도를 넘었습니다. 잠시 뒤 다시 시도하세요") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"Claude 호출 실패 (HTTP {exc.status_code})") from exc
        except anthropic.APITimeoutError as exc:
            raise AIError("Claude 응답이 너무 오래 걸려 중단했습니다") from exc
        except anthropic.APIConnectionError as exc:
            raise AIError("Anthropic API 에 연결할 수 없습니다 (네트워크 확인)") from exc

        if msg.stop_reason == "refusal":
            raise AIError("Claude 가 이 메일 정리를 거절했습니다")
        if msg.stop_reason == "max_tokens":
            raise AIError("응답이 길어 잘렸습니다. 다시 시도하세요")
        text = next((b.text for b in msg.content if isinstance(b, BetaTextBlock)), None)
        if text is None:
            raise AIError("Claude 응답에 내용이 없습니다")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AIError("Claude 응답이 JSON 형식이 아닙니다") from exc
        if not isinstance(data, dict):
            raise AIError("Claude 응답이 JSON 객체가 아닙니다")
        usage = msg.usage
        log.info(
            "Claude 호출",
            extra={
                "model": msg.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "request_id": msg._request_id,
            },
        )
        return LLMReply(
            data=data,
            model=msg.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
        )

    def _get_client(self) -> anthropic.Anthropic:
        key = self._api_key()
        if self._client is None or key != self._client_key:
            self._client = anthropic.Anthropic(
                api_key=key, timeout=TIMEOUT_S, max_retries=MAX_RETRIES
            )
            self._client_key = key
        return self._client
