"""반복 일정(RRULE) 펼치기 — 캘린더 앱에서 흔히 만드는 규칙만 (ADR 0012).

지원: FREQ=DAILY·WEEKLY·MONTHLY·YEARLY, INTERVAL, COUNT, UNTIL,
BYDAY(WEEKLY 요일·MONTHLY 'n번째 요일'), BYMONTHDAY, BYMONTH, WKST.
그 밖의 부분(BYSETPOS·BYHOUR 등)은 무시한다 — 표시용이라 근사로 충분.
반복 시각은 시작 시각의 '벽시계 시각'을 그 시간대로 유지한다 (서머타임이 있어도 같은 시각).
"""

from __future__ import annotations

import calendar
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from dpm.adapters.calendar.ical import parse_when_value

_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
MAX_DAYS = 366 * 30  # 오래된 반복 일정도 30년까지만 따라간다


@dataclass(frozen=True, slots=True)
class Rule:
    freq: str
    interval: int = 1
    count: int | None = None
    until: date | datetime | None = None
    byday: tuple[tuple[int, int], ...] = ()  # (n번째 — 0 은 매번, 요일 0=월)
    bymonthday: tuple[int, ...] = ()
    bymonth: tuple[int, ...] = ()
    wkst: int = 0


def parse_rule(text: str, default: tzinfo) -> Rule:
    parts = dict(p.split("=", 1) for p in text.strip().split(";") if "=" in p)
    parts = {k.upper(): v for k, v in parts.items()}
    freq = parts.get("FREQ", "").upper()
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        raise ValueError(f"지원하지 않는 반복: {freq or text}")
    byday = []
    for item in filter(None, parts.get("BYDAY", "").upper().split(",")):
        n, code = item[:-2], item[-2:]
        if code in _DAYS:
            byday.append((int(n) if n not in ("", "+") else 0, _DAYS[code]))
    return Rule(
        freq=freq,
        interval=max(1, int(parts.get("INTERVAL", "1") or 1)),
        count=int(parts["COUNT"]) if parts.get("COUNT", "").isdigit() else None,
        until=parse_when_value(parts["UNTIL"], {}, default) if parts.get("UNTIL") else None,
        byday=tuple(byday),
        bymonthday=_ints(parts.get("BYMONTHDAY", "")),
        bymonth=_ints(parts.get("BYMONTH", "")),
        wkst=_DAYS.get(parts.get("WKST", "MO").upper(), 0),
    )


def occurrences(start: date | datetime, rule: Rule, *, until: date) -> Iterator[date | datetime]:
    """start 부터 until(그 날 포함)까지 규칙에 맞는 시작 시각들. start 자체가 첫 번째다."""
    first = start.date() if isinstance(start, datetime) else start
    produced = 0
    for i in range(MAX_DAYS):
        day = first + timedelta(days=i)
        if day > until:
            return
        if i and not _matches(day, first, rule):
            continue
        at = _at(day, start)
        if rule.until is not None and _after(at, rule.until):
            return
        produced += 1
        if rule.count is not None and produced > rule.count:
            return
        yield at


def _at(day: date, start: date | datetime) -> date | datetime:
    if isinstance(start, datetime):
        return datetime.combine(day, start.timetz())
    return day


def _after(at: date | datetime, until: date | datetime) -> bool:
    if isinstance(at, datetime) and isinstance(until, datetime):
        return at > until
    a = at.date() if isinstance(at, datetime) else at
    u = until.date() if isinstance(until, datetime) else until
    return a > u


def _matches(day: date, first: date, r: Rule) -> bool:
    if r.bymonth and day.month not in r.bymonth:
        return False
    if r.freq == "DAILY":
        return (day - first).days % r.interval == 0 and _plain_days_ok(day, r)
    if r.freq == "WEEKLY":
        weeks = (_week_start(day, r.wkst) - _week_start(first, r.wkst)).days // 7
        wanted = {wd for _, wd in r.byday} or {first.weekday()}
        return weeks % r.interval == 0 and day.weekday() in wanted
    if r.freq == "MONTHLY":
        months = (day.year - first.year) * 12 + day.month - first.month
        return months % r.interval == 0 and _in_month_ok(day, first, r)
    years = day.year - first.year  # YEARLY
    if years % r.interval:
        return False
    if not r.bymonth and day.month != first.month:
        return False
    return _in_month_ok(day, first, r)


def _plain_days_ok(day: date, r: Rule) -> bool:
    return not r.byday or day.weekday() in {wd for _, wd in r.byday}


def _in_month_ok(day: date, first: date, r: Rule) -> bool:
    if r.bymonthday:
        last = calendar.monthrange(day.year, day.month)[1]
        return any(day.day == (d if d > 0 else last + d + 1) for d in r.bymonthday)
    if r.byday:
        return any(_nth_weekday(day, n, wd) for n, wd in r.byday)
    return day.day == first.day


def _nth_weekday(day: date, n: int, wd: int) -> bool:
    if day.weekday() != wd:
        return False
    if n == 0:
        return True
    if n > 0:
        return (day.day - 1) // 7 + 1 == n
    last = calendar.monthrange(day.year, day.month)[1]
    return (last - day.day) // 7 + 1 == -n


def _week_start(day: date, wkst: int) -> date:
    return day - timedelta(days=(day.weekday() - wkst) % 7)


def _ints(text: str) -> tuple[int, ...]:
    out = []
    for item in text.split(","):
        item = item.strip()
        if item.lstrip("+-").isdigit():
            out.append(int(item))
    return tuple(out)
