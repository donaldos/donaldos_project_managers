"""캘린더 서비스 (ADR 0012) — 가짜 캘린더로 7일 묶기와 실패 처리를 본다."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from dpm.core.errors import CalendarError
from dpm.domain.calendar import CalendarEvent, CalendarFeed
from dpm.services.calendar import CalendarService
from tests.fakes.clock import FixedClock

KST = ZoneInfo("Asia/Seoul")


class FakeCalendar:
    def __init__(self, name: str, events: list[CalendarEvent] | None = None) -> None:
        self.name = name
        self._events = events
        self.asked: list[tuple[datetime, datetime]] = []

    def events(self, start: datetime, end: datetime) -> CalendarFeed:
        self.asked.append((start, end))
        if self._events is None:
            raise CalendarError("캘린더를 받을 수 없습니다: HTTP 404")
        return CalendarFeed(self.name, tuple(self._events))


def test_오늘_앞뒤_3일을_PC_시간대로_묶는다() -> None:
    meeting = CalendarEvent(
        "회의", datetime(2026, 12, 3, 10, tzinfo=KST), datetime(2026, 12, 3, 11, tzinfo=KST)
    )
    cal = FakeCalendar("업무", [meeting])
    # FixedClock: 2026-12-03 09:00 UTC = 18:00 KST
    week = CalendarService([cal], FixedClock(), tz=KST).week()

    assert week.days[0].day == date(2026, 11, 30)
    assert len(week.days) == 7
    assert week.today is not None and week.today.day == date(2026, 12, 3)
    assert [e.title for e in week.today.events] == ["회의"]
    assert cal.asked == [(datetime(2026, 11, 30, tzinfo=KST), datetime(2026, 12, 7, tzinfo=KST))]
    assert week.problems == () and week.configured


def test_한_캘린더가_실패해도_나머지는_보여_준다() -> None:
    ok = FakeCalendar("개인", [CalendarEvent("휴가", date(2026, 12, 4), date(2026, 12, 5))])
    week = CalendarService([FakeCalendar("업무"), ok], FixedClock(), tz=KST, around=1).week()

    assert len(week.days) == 3
    assert week.problems == ("업무: 캘린더를 받을 수 없습니다: HTTP 404",)
    assert [e.title for d in week.days for e in d.events] == ["휴가"]


def test_캘린더가_없으면_설정_안_됨() -> None:
    week = CalendarService([], FixedClock(), tz=KST).week()

    assert not week.configured
    assert all(not d.events for d in week.days)
