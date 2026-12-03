"""시계 포트."""

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """현재 시각 (UTC, timezone-aware)."""
        ...
