"""`LLMClient` 가짜 구현 — 실제 API 를 부르지 않는다. 받은 요청을 `calls` 에 남긴다."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from dpm.core.errors import AIError
from dpm.ports.llm import Effort, LLMReply


def digest_data(**over: Any) -> dict[str, Any]:
    """정리 응답 한 벌 (필요한 필드만 바꿔 쓴다)."""
    data: dict[str, Any] = {
        "headline": "견적서 수정 요청",
        "summary": "고객이 견적서 단가 수정을 요청했다.",
        "requests": [{"who": "김과장", "what": "수정 견적서 회신", "due": "2026-12-04"}],
        "responses": ["단가를 다시 계산해 금요일까지 회신"],
        "todos": [{"owner": "me", "text": "견적서 수정", "due": "2026-12-04"}],
        "cautions": ["부가세 별도 표기"],
    }
    data.update(over)
    return data


@dataclass
class FakeLLM:
    data: dict[str, Any] = field(default_factory=digest_data)
    model: str = "claude-sonnet-5-5"
    input_tokens: int = 1_000
    output_tokens: int = 500
    error: str = ""  # 있으면 AIError 를 낸다
    calls: list[dict[str, Any]] = field(default_factory=list)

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
        self.calls.append(
            {"model": model, "system": system, "prompt": prompt, "schema": schema, "effort": effort}
        )
        if self.error:
            raise AIError(self.error)
        return LLMReply(
            data=self.data,
            model=self.model,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )
