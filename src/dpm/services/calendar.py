"""캘린더 보기 (ADR 0012) — 오늘 앞뒤 며칠의 일정을 날별로. 읽기만 하고 저장하지 않는다."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import tzinfo

from dpm.core.errors import CalendarError
from dpm.domain.calendar import CalendarEvent, CalendarWeek, days_around, group_by_day, window
from dpm.ports.calendar import CalendarSource
from dpm.ports.clock import Clock

log = logging.getLogger(__name__)


class CalendarService:
    def __init__(
        self,
        sources: Sequence[CalendarSource],
        clock: Clock,
        *,
        tz: tzinfo,
        around: int = 3,
    ) -> None:
        self._sources = list(sources)
        self._clock = clock
        self._tz = tz
        self._around = around

    @property
    def configured(self) -> bool:
        return bool(self._sources)

    def week(self) -> CalendarWeek:
        """오늘(이 PC 시간대 기준) 앞뒤 around 일. 한 캘린더가 실패해도 나머지는 보여 준다."""
        today = self._clock.now().astimezone(self._tz).date()
        days = days_around(today, self._around)
        start, end = window(days, self._tz)
        events: list[CalendarEvent] = []
        problems: list[str] = []
        for source in self._sources:
            try:
                events += source.events(start, end).events
            except CalendarError as exc:
                problems.append(f"{source.name}: {exc}")
        return CalendarWeek(
            group_by_day(events, days, self._tz, today=today),
            self._tz,
            tuple(problems),
            configured=self.configured,
        )
