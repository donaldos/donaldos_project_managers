"""`Clock` 가짜 구현 — 시각을 고정하고 필요할 때 앞으로 돌린다."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

DEFAULT_NOW = datetime(2026, 12, 3, 9, 0, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self, now: datetime = DEFAULT_NOW) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> datetime:
        self.current += timedelta(**kwargs)
        return self.current
