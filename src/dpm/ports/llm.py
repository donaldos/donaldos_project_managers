"""LLM 호출 포트 (ADR 0008·0014). 첫 구현은 Anthropic API, 테스트는 가짜 구현만 쓴다."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True, slots=True)
class LLMReply:
    """구조화 출력 응답. model 은 실제로 답한 모델 (거절 시 다른 모델로 넘어갈 수 있다)."""

    data: dict[str, Any]
    model: str
    input_tokens: int
    output_tokens: int


class LLMClient(Protocol):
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
        """schema(JSON 스키마)에 맞는 JSON 하나를 받는다.

        구현은 키 없음·인증·요청 한도·연결·거절·형식 오류를 `dpm.core.errors.AIError` 로 감싼다.
        """
        ...
