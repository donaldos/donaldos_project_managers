"""캘린더 포트 (ADR 0012) — 외부 캘린더를 읽기만 한다."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from dpm.domain.calendar import CalendarFeed


class CalendarSource(Protocol):
    @property
    def name(self) -> str:
        """설정의 캘린더 이름 (비밀값 calendar:<name> 의 열쇠)."""
        ...

    def events(self, start: datetime, end: datetime) -> CalendarFeed:
        """[start, end) 와 겹치는 일정 (반복 일정은 펼쳐서). 실패하면 CalendarError."""
        ...
