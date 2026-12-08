"""캘린더 일정 (ADR 0012) — 외부 캘린더에서 읽어 와 화면에 보여 주기만 한다 (DB 저장 없음).

종일 일정은 date, 시간 일정은 timezone-aware datetime 으로 둔다. 끝은 포함하지 않는다(RFC 5545).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo

WEEKDAYS = ("월", "화", "수", "목", "금", "토", "일")


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    title: str
    start: date | datetime
    end: date | datetime
    location: str = ""
    calendar: str = ""  # 어느 캘린더에서 왔는지 (설정의 이름)

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def days(self, tz: tzinfo) -> list[date]:
        """이 일정이 걸친 날들 (tz 기준). 끝 시각이 자정이면 그날은 빼고, 0분 일정은 시작일만."""
        first, last = _local_day(self.start, tz), _local_day(self.end, tz)
        if self.all_day or (isinstance(self.end, datetime) and _is_midnight(self.end, tz)):
            last -= timedelta(days=1)
        last = max(first, last)
        return [first + timedelta(days=i) for i in range((last - first).days + 1)]

    def time_label(self, tz: tzinfo) -> str:
        """'종일' 또는 '09:00~10:30'. 끝이 다른 날이면 시작 시각만."""
        if not isinstance(self.start, datetime) or not isinstance(self.end, datetime):
            return "종일"
        start, end = self.start.astimezone(tz), self.end.astimezone(tz)
        if end <= start or end.date() != start.date():
            return start.strftime("%H:%M")
        return f"{start:%H:%M}~{end:%H:%M}"


@dataclass(frozen=True, slots=True)
class CalendarFeed:
    """캘린더 하나에서 기간 안의 일정."""

    name: str  # 캘린더 자체의 이름 (예: Google 의 캘린더 이름)
    events: tuple[CalendarEvent, ...]


@dataclass(frozen=True, slots=True)
class CalendarDay:
    day: date
    events: tuple[CalendarEvent, ...]
    today: bool = False

    @property
    def weekday(self) -> str:
        return WEEKDAYS[self.day.weekday()]

    @property
    def weekend(self) -> bool:
        return self.day.weekday() >= 5


@dataclass(frozen=True, slots=True)
class CalendarWeek:
    """대시보드용: 오늘 앞뒤 며칠의 날별 일정과, 읽지 못한 캘린더의 알림."""

    days: tuple[CalendarDay, ...]
    tz: tzinfo
    problems: tuple[str, ...] = ()
    configured: bool = True

    @property
    def today(self) -> CalendarDay | None:
        return next((d for d in self.days if d.today), None)


def days_around(today: date, around: int) -> list[date]:
    return [today + timedelta(days=i) for i in range(-around, around + 1)]


def window(days: Sequence[date], tz: tzinfo) -> tuple[datetime, datetime]:
    """날 목록 전체를 덮는 [시작, 끝) 시각."""
    start = datetime.combine(days[0], time(), tz)
    end = datetime.combine(days[-1] + timedelta(days=1), time(), tz)
    return start, end


def group_by_day(
    events: Iterable[CalendarEvent], days: Sequence[date], tz: tzinfo, *, today: date
) -> tuple[CalendarDay, ...]:
    """날별로 나눈다. 한 날 안에서는 종일·전날부터 이어진 일정 먼저, 그다음 시작 시각 순."""
    buckets: dict[date, list[CalendarEvent]] = {d: [] for d in days}
    for event in events:
        for d in event.days(tz):
            if d in buckets:
                buckets[d].append(event)
    return tuple(
        CalendarDay(d, tuple(sorted(buckets[d], key=lambda e: _sort_key(e, tz, d))), d == today)
        for d in days
    )


def _sort_key(event: CalendarEvent, tz: tzinfo, day: date) -> tuple[int, str, str]:
    if not isinstance(event.start, datetime) or event.start.astimezone(tz).date() < day:
        return (0, "", event.title)
    return (1, event.start.astimezone(tz).strftime("%H:%M"), event.title)


def _local_day(at: date | datetime, tz: tzinfo) -> date:
    return at.astimezone(tz).date() if isinstance(at, datetime) else at


def _is_midnight(at: datetime, tz: tzinfo) -> bool:
    return at.astimezone(tz).time() == time()
