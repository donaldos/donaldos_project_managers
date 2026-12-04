"""시스템 시계. 코드는 `ports.clock.Clock` 으로 받아 쓰고, 테스트는 가짜 시계를 주입한다."""

from datetime import UTC, datetime, tzinfo


class SystemClock:
    def now(self) -> datetime:
        """현재 시각 (UTC, timezone-aware)."""
        return datetime.now(UTC)


def file_stamp(at: datetime, *, seconds: bool = True, tz: tzinfo | None = None) -> str:
    """파일 이름에 넣는 시각 — 사람이 보는 이름이라 이 PC 의 현지 시각 (예: 20261203-180000).

    DB·로그에 저장하는 시각은 계속 UTC 다. tz 는 테스트에서 시간대를 고정할 때만 준다.
    """
    return at.astimezone(tz).strftime("%Y%m%d-%H%M%S" if seconds else "%Y%m%d-%H%M")
