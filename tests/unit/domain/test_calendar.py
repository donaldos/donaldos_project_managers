"""캘린더 domain (ADR 0012) — 날 범위, 날별 묶기, 시간 표시."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from dpm.domain.calendar import CalendarEvent, days_around, group_by_day, window

KST = ZoneInfo("Asia/Seoul")
TODAY = date(2026, 12, 3)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


def test_오늘_앞뒤_3일은_7일() -> None:
    days = days_around(TODAY, 3)

    assert days[0] == date(2026, 11, 30) and days[-1] == date(2026, 12, 6)
    assert len(days) == 7
    assert window(days, KST) == (datetime(2026, 11, 30, tzinfo=KST), at(7, 0))


def test_날별로_묶고_종일_먼저_시각_순() -> None:
    events = [
        CalendarEvent("오후", at(3, 14), at(3, 15)),
        CalendarEvent("오전", at(3, 9), at(3, 10)),
        CalendarEvent("종일", date(2026, 12, 3), date(2026, 12, 4)),
        CalendarEvent("밤샘", at(4, 23), at(5, 1)),
        CalendarEvent("자정까지", at(5, 22), at(6, 0)),
    ]

    days = {d.day.day: d for d in group_by_day(events, days_around(TODAY, 3), KST, today=TODAY)}

    assert [e.title for e in days[3].events] == ["종일", "오전", "오후"]
    assert days[3].today and not days[4].today
    assert [e.title for e in days[4].events] == ["밤샘"]
    assert [e.title for e in days[5].events] == ["밤샘", "자정까지"]
    assert days[6].events == ()  # 자정에 끝나면 다음 날로 넘기지 않음
    assert days[5].weekday == "토" and days[5].weekend


def test_시간_표시() -> None:
    assert CalendarEvent("a", at(3, 9), at(3, 10, 30)).time_label(KST) == "09:00~10:30"
    assert CalendarEvent("b", at(3, 23), at(4, 1)).time_label(KST) == "23:00"
    assert CalendarEvent("c", date(2026, 12, 3), date(2026, 12, 4)).time_label(KST) == "종일"
    utc = CalendarEvent("d", datetime(2026, 12, 3, 1, tzinfo=ZoneInfo("UTC")), at(3, 11))
    assert utc.time_label(KST) == "10:00~11:00"
