"""iCal 비공개 주소로 캘린더 읽기 (ADR 0012). 캘린더에는 아무것도 쓰지 않는다.

- 주소는 비밀값(keyring `calendar:<이름>`)이다. 오류 메시지·로그에 넣지 않는다.
- 받은 내용은 메모리에만 잠깐(기본 5분) 둔다 — 대시보드를 열 때마다 받지 않게. DB 저장 없음.
- expect_name 을 주면 캘린더 이름(X-WR-CALNAME)이 같을 때만 쓴다
  (다른 캘린더 주소를 넣은 실수 방지).
"""

from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date, datetime, timedelta, tzinfo

from dpm.adapters.calendar.ical import (
    Calendar,
    Component,
    parse_calendar,
    parse_duration,
    parse_when,
    parse_when_value,
    zone,
)
from dpm.adapters.calendar.recurrence import occurrences, parse_rule
from dpm.core.errors import CalendarError
from dpm.domain.calendar import CalendarEvent, CalendarFeed

log = logging.getLogger(__name__)

TTL_S = 300.0  # 받은 캘린더를 다시 쓰는 시간
RETRY_S = 60.0  # 실패한 뒤 다시 시도하기까지 (그동안은 같은 오류)
TIMEOUT_S = 15
MAX_BYTES = 20 * 1024 * 1024


def fetch_url(url: str) -> bytes:
    """https 주소의 내용. 실패하면 CalendarError (주소는 메시지에 넣지 않는다)."""
    if not url.lower().startswith("https://"):
        raise CalendarError("캘린더 주소는 https:// 로 시작해야 합니다")
    request = urllib.request.Request(url, headers={"User-Agent": "dpm-calendar"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as res:
            data: bytes = res.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        hint = " — 비공개 주소가 바뀌었거나(재설정) 잘못됨" if exc.code in (401, 403, 404) else ""
        raise CalendarError(f"캘린더를 받을 수 없습니다: HTTP {exc.code}{hint}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise CalendarError(f"캘린더 서버에 연결할 수 없습니다 ({type(reason).__name__})") from None
    if len(data) > MAX_BYTES:
        raise CalendarError("캘린더가 너무 큽니다 (20MB 초과)")
    return data


class IcalSource:
    def __init__(
        self,
        name: str,
        url: Callable[[], str],
        *,
        default_tz: tzinfo,
        expect_name: str = "",
        fetch: Callable[[str], bytes] | None = None,
        ttl_s: float = TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._name = name
        self._url = url
        self._tz = default_tz
        self._expect = expect_name.strip()
        self._fetch = fetch or fetch_url
        self._ttl = ttl_s
        self._monotonic = monotonic
        self._cached: tuple[float, Calendar | CalendarError] | None = None

    @property
    def name(self) -> str:
        return self._name

    def events(self, start: datetime, end: datetime) -> CalendarFeed:
        cal = self._calendar()
        if self._expect and cal.name.strip().casefold() != self._expect.casefold():
            raise CalendarError(
                f"설정한 캘린더('{self._expect}')가 아닙니다: '{cal.name or '이름 없음'}' "
                "— 그 캘린더의 비공개 주소인지 확인하세요"
            )
        tz = zone(cal.timezone, self._tz)
        return CalendarFeed(cal.name, tuple(expand(cal, start, end, tz=tz, label=self._name)))

    def _calendar(self) -> Calendar:
        now = self._monotonic()
        if self._cached is not None:
            at, cached = self._cached
            limit = RETRY_S if isinstance(cached, CalendarError) else self._ttl
            if now - at < limit:
                if isinstance(cached, CalendarError):
                    raise cached
                return cached
        value: Calendar | CalendarError
        try:
            value = parse_calendar(self._fetch(self._url()))
        except CalendarError as exc:
            value = exc
        except ValueError:
            value = CalendarError("캘린더 내용을 읽을 수 없습니다 (iCal 형식이 아님)")
        self._cached = (now, value)
        if isinstance(value, CalendarError):
            log.warning("캘린더 읽기 실패", extra={"calendar": self._name, "error": str(value)})
            raise value
        return value


def expand(
    cal: Calendar, start: datetime, end: datetime, *, tz: tzinfo, label: str = ""
) -> list[CalendarEvent]:
    """[start, end) 와 겹치는 일정. 반복은 펼치고, 바뀐 회차(RECURRENCE-ID)는 바꿔 끼운다."""
    masters: list[Component] = []
    overrides: dict[str, dict[object, Component]] = {}
    for event in cal.events:
        rid = event.first("RECURRENCE-ID")
        if rid is not None:
            key = _key(parse_when(rid, tz))
            overrides.setdefault(event.text("UID"), {})[key] = event
        else:
            masters.append(event)

    found: list[CalendarEvent] = []
    for master in masters:
        replaced = overrides.get(master.text("UID"), {})
        try:
            found += _master_events(master, start, end, tz, label, set(replaced))
        except ValueError:
            log.warning("일정 하나를 읽지 못함", extra={"calendar": label})
    for group in overrides.values():
        for event in group.values():
            if _cancelled(event):
                continue
            try:
                found += _overlapping([_event(event, tz, label)], start, end, tz)
            except ValueError:
                log.warning("일정 하나를 읽지 못함", extra={"calendar": label})
    return found


def _master_events(
    master: Component,
    start: datetime,
    end: datetime,
    tz: tzinfo,
    label: str,
    replaced: set[object],
) -> list[CalendarEvent]:
    if _cancelled(master):
        return []
    first = _event(master, tz, label)
    rrule = master.first("RRULE")
    if rrule is None:
        return _overlapping([first], start, end, tz)
    excluded = set(replaced)
    for prop in master.all("EXDATE"):
        for value in prop.value.split(","):
            excluded.add(_key(parse_when_value(value, prop.params, tz)))
    length = _length(first)
    last_day = end.astimezone(tz).date()
    events = []
    for at in occurrences(first.start, parse_rule(rrule.value, tz), until=last_day):
        if _key(at) in excluded:
            continue
        events.append(CalendarEvent(first.title, at, at + length, first.location, label))
    return _overlapping(events, start, end, tz)


def _event(c: Component, tz: tzinfo, label: str) -> CalendarEvent:
    dtstart = c.first("DTSTART")
    if dtstart is None:
        raise ValueError("DTSTART 없음")
    begin = parse_when(dtstart, tz)
    dtend, duration = c.first("DTEND"), c.first("DURATION")
    if dtend is not None:
        finish = parse_when(dtend, tz)
    elif duration is not None:
        finish = begin + parse_duration(duration.value)
    else:
        finish = begin if isinstance(begin, datetime) else begin + timedelta(days=1)
    title = c.text("SUMMARY") or "(제목 없음)"
    return CalendarEvent(title, begin, finish, c.text("LOCATION"), label)


def _length(event: CalendarEvent) -> timedelta:
    if isinstance(event.start, datetime) and isinstance(event.end, datetime):
        return event.end - event.start
    if not isinstance(event.start, datetime) and not isinstance(event.end, datetime):
        return event.end - event.start
    return timedelta()


def _overlapping(
    events: list[CalendarEvent], start: datetime, end: datetime, tz: tzinfo
) -> list[CalendarEvent]:
    first_day, end_day = start.astimezone(tz).date(), end.astimezone(tz).date()
    kept = []
    for e in events:
        if isinstance(e.start, datetime) and isinstance(e.end, datetime):
            if e.start < end and (e.end > start or (e.end == e.start and e.start >= start)):
                kept.append(e)
        elif (
            not isinstance(e.start, datetime)
            and not isinstance(e.end, datetime)
            and e.start < end_day
            and max(e.end, e.start + timedelta(days=1)) > first_day
        ):
            kept.append(e)
    return kept


def _cancelled(c: Component) -> bool:
    return c.text("STATUS").upper() == "CANCELLED"


def _key(at: date | datetime) -> object:
    """같은 회차인지 비교하는 열쇠 — 시각은 UTC 순간으로, 종일은 날짜로."""
    if isinstance(at, datetime):
        return ("t", at.timestamp())
    return ("d", at.isoformat())
