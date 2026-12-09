"""AI 호출 사용량과 비용 (ADR 0014) — 하루 예산(`[ai] daily_budget_usd`)을 지키는 데 쓴다.

비용은 응답의 토큰 수와 모델 가격(100만 토큰당 달러)으로 계산한 추정치다.
모르는 모델은 비싼 쪽 가격으로 계산해 예산을 넘기지 않게 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

# (입력, 출력) 100만 토큰당 달러 — Anthropic 공개 가격 (2026-11 기준)
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
}
UNKNOWN_PRICE = (10.00, 50.00)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = MODEL_PRICES.get(model, UNKNOWN_PRICE)
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


@dataclass(frozen=True, slots=True)
class AiUsage:
    """AI 호출 한 번. feature = 어떤 기능에서 불렀는지 (예: mail_digest)."""

    at: datetime
    feature: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float

    @classmethod
    def of(
        cls, *, at: datetime, feature: str, model: str, input_tokens: int, output_tokens: int
    ) -> AiUsage:
        return cls(
            at=at,
            feature=feature,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd(model, input_tokens, output_tokens),
        )
