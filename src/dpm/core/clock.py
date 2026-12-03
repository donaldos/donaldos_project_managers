"""시스템 시계. 코드는 `ports.clock.Clock` 으로 받아 쓰고, 테스트는 가짜 시계를 주입한다."""

from datetime import UTC, datetime


class SystemClock:
    def now(self) -> datetime:
        """현재 시각 (UTC, timezone-aware)."""
        return datetime.now(UTC)
