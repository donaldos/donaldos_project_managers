"""iCal 캘린더 읽기 (ADR 0012) — 구글 캘린더 모양의 .ics 로 해석·반복·캐시·이름 확인을 본다."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from dpm.adapters.calendar.ical import parse_calendar, parse_line, unfold
from dpm.adapters.calendar.ical_source import IcalSource, expand, fetch_url
from dpm.core.errors import CalendarError
from tests.fakes.ical import event, ics

KST = ZoneInfo("Asia/Seoul")
# 2026-11-30(월) 00:00 ~ 2026-12-07(월) 00:00 KST — 오늘(12-03) 앞뒤 3일
START = datetime(2026, 11, 30, tzinfo=KST)
END = datetime(2026, 12, 7, tzinfo=KST)


def titles(data: bytes) -> list[tuple[str, object]]:
    found = expand(parse_calendar(data), START, END, tz=KST)
    return sorted((e.title, e.start) for e in found)


# ---------------------------------------------------------------- 문법


def test_줄_접기와_매개변수_따옴표() -> None:
    lines = unfold('SUMMARY:긴 제\r\n 목\r\nDTSTART;TZID="Asia/Seoul":20261203T100000\r\n')
    prop = parse_line(lines[1])

    assert lines[0] == "SUMMARY:긴 제목"
    assert prop is not None and prop.params == {"TZID": "Asia/Seoul"}
    assert prop.value == "20261203T100000"


def test_캘린더_이름과_일정을_읽는다() -> None:
    data = ics(
        event(
            "DTSTART;TZID=Asia/Seoul:20261203T100000",
            "DTEND;TZID=Asia/Seoul:20261203T113000",
            "SUMMARY:효성 주간 회의\\, 2차",
            "LOCATION:본사 3층",
            "BEGIN:VALARM",
            "SUMMARY:알림 — 일정 제목이 아님",
            "END:VALARM",
        )
    )

    cal = parse_calendar(data)
    found = expand(cal, START, END, tz=KST)

    assert cal.name == "페르소나에이아이 업무대시보드"
    assert [(e.title, e.location) for e in found] == [("효성 주간 회의, 2차", "본사 3층")]
    assert found[0].start == datetime(2026, 12, 3, 10, tzinfo=KST)
    assert found[0].time_label(KST) == "10:00~11:30"


def test_iCal_이_아니면_오류() -> None:
    with pytest.raises(ValueError):
        parse_calendar(b"<html>login</html>")


# ---------------------------------------------------------------- 기간·종류


def test_기간_밖과_취소된_일정은_뺀다() -> None:
    data = ics(
        event("DTSTART:20261203T010000Z", "DTEND:20261203T020000Z", "SUMMARY:안", uid="a"),
        event("DTSTART:20261210T010000Z", "DTEND:20261210T020000Z", "SUMMARY:밖", uid="b"),
        event("DTSTART:20261129T140000Z", "DTEND:20261129T150000Z", "SUMMARY:경계", uid="c"),
        event("DTSTART:20261204T010000Z", "STATUS:CANCELLED", "SUMMARY:취소", uid="d"),
    )

    # 11-29 14:00Z = 11-29 23:00 KST → 창(11-30 00:00 KST~) 밖
    assert [t for t, _ in titles(data)] == ["안"]


def test_종일_일정과_여러_날_일정() -> None:
    data = ics(
        event("DTSTART;VALUE=DATE:20261203", "DTEND;VALUE=DATE:20261204", "SUMMARY:하루", uid="a"),
        event("DTSTART;VALUE=DATE:20261128", "DTEND;VALUE=DATE:20261201", "SUMMARY:출장", uid="b"),
        event("DTSTART;VALUE=DATE:20261207", "SUMMARY:다음주", uid="c"),
    )

    found = {e.title: e for e in expand(parse_calendar(data), START, END, tz=KST)}

    assert set(found) == {"하루", "출장"}
    assert found["하루"].all_day and found["하루"].days(KST) == [date(2026, 12, 3)]
    assert found["출장"].days(KST)[-1] == date(2026, 11, 30)  # 끝 날짜는 포함하지 않음


# ---------------------------------------------------------------- 반복


def test_매주_반복과_제외일_바뀐_회차() -> None:
    data = ics(
        event(
            "DTSTART;TZID=Asia/Seoul:20261005T093000",
            "DTEND;TZID=Asia/Seoul:20261005T100000",
            "RRULE:FREQ=WEEKLY;BYDAY=MO,TH",
            "EXDATE;TZID=Asia/Seoul:20261130T093000",
            "SUMMARY:스탠드업",
            uid="r1",
        ),
        event(
            "RECURRENCE-ID;TZID=Asia/Seoul:20261203T093000",
            "DTSTART;TZID=Asia/Seoul:20261203T140000",
            "DTEND;TZID=Asia/Seoul:20261203T143000",
            "SUMMARY:스탠드업(오후로)",
            uid="r1",
        ),
    )

    assert titles(data) == [
        ("스탠드업(오후로)", datetime(2026, 12, 3, 14, tzinfo=KST)),
    ]  # 11-30(월)은 제외, 12-03(목)은 바뀐 회차, 12-07(월)은 창 밖


@pytest.mark.parametrize(
    ("rule", "start", "expected"),
    [
        ("FREQ=DAILY;INTERVAL=2", "20261129", ["2026-12-01", "2026-12-03", "2026-12-05"]),
        ("FREQ=DAILY;COUNT=3", "20261201", ["2026-12-01", "2026-12-02", "2026-12-03"]),
        ("FREQ=DAILY;UNTIL=20261201T235959Z", "20261130", ["2026-11-30", "2026-12-01"]),
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=WE", "20261118", ["2026-12-02"]),
        ("FREQ=MONTHLY;BYMONTHDAY=1", "20260601", ["2026-12-01"]),
        ("FREQ=MONTHLY;BYDAY=1TH", "20260702", ["2026-12-03"]),
        ("FREQ=MONTHLY;BYDAY=-1MO", "20260629", ["2026-11-30"]),
        ("FREQ=MONTHLY", "20260504", ["2026-12-04"]),
        ("FREQ=YEARLY", "20201205", ["2026-12-05"]),
    ],
)
def test_반복_규칙(rule: str, start: str, expected: list[str]) -> None:
    data = ics(event(f"DTSTART;VALUE=DATE:{start}", f"RRULE:{rule}", "SUMMARY:반복"))

    found = expand(parse_calendar(data), START, END, tz=KST)

    assert sorted(str(e.start) for e in found) == expected


def test_반복_시각은_그_시간대의_벽시계_시각을_유지한다() -> None:
    ny = ZoneInfo("America/New_York")  # 11-01 에 서머타임이 끝난다
    data = ics(
        event(
            "DTSTART;TZID=America/New_York:20261026T090000",
            "DTEND;TZID=America/New_York:20261026T100000",
            "RRULE:FREQ=WEEKLY",
            "SUMMARY:뉴욕",
        )
    )

    found = expand(parse_calendar(data), START, END, tz=KST)

    assert [e.start for e in found] == [datetime(2026, 11, 30, 9, tzinfo=ny)]
    assert found[0].start.utcoffset() is not None
    assert found[0].start.astimezone(UTC).hour == 14  # EST(-5)


# ---------------------------------------------------------------- 소스


class Fetcher:
    def __init__(self, data: bytes | Exception) -> None:
        self.data = data
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class Ticker:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


SECRET_URL = "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics"
DATA = ics(event("DTSTART:20261203T010000Z", "DTEND:20261203T020000Z", "SUMMARY:회의"))


def source(fetch: Fetcher, ticker: Ticker | None = None, **kw: str) -> IcalSource:
    return IcalSource(
        "업무",
        lambda: SECRET_URL,
        default_tz=KST,
        fetch=fetch,
        monotonic=ticker or Ticker(),
        **kw,  # type: ignore[arg-type]
    )


def test_받은_캘린더는_5분_동안_다시_받지_않는다() -> None:
    fetch, ticker = Fetcher(DATA), Ticker()
    src = source(fetch, ticker)

    src.events(START, END)
    ticker.now = 299
    feed = src.events(START, END)
    ticker.now = 301
    src.events(START, END)

    assert feed.name == "페르소나에이아이 업무대시보드"
    assert [e.calendar for e in feed.events] == ["업무"]
    assert len(fetch.calls) == 2


def test_캘린더_이름이_다르면_보여_주지_않는다() -> None:
    src = source(Fetcher(DATA), expect_name="다른 캘린더")

    with pytest.raises(CalendarError, match="다른 캘린더"):
        src.events(START, END)


def test_캘린더_이름은_대소문자·앞뒤_공백을_무시한다() -> None:
    feed = source(Fetcher(DATA), expect_name=" 페르소나에이아이 업무대시보드 ").events(START, END)

    assert len(feed.events) == 1


def test_실패는_1분_동안_같은_오류이고_주소를_드러내지_않는다() -> None:
    fetch, ticker = Fetcher(CalendarError("캘린더를 받을 수 없습니다: HTTP 404")), Ticker()
    src = source(fetch, ticker)

    for _ in range(3):
        with pytest.raises(CalendarError) as info:
            src.events(START, END)
        assert SECRET_URL not in str(info.value)
    ticker.now = 61
    with pytest.raises(CalendarError):
        src.events(START, END)

    assert len(fetch.calls) == 2


def test_iCal_이_아닌_내용은_오류() -> None:
    with pytest.raises(CalendarError, match="iCal"):
        source(Fetcher(b"<html>")).events(START, END)


@pytest.mark.parametrize("url", ["http://example.com/a.ics", "file:///etc/passwd", "webcal://x"])
def test_https_가_아닌_주소는_받지_않는다(url: str) -> None:
    with pytest.raises(CalendarError, match="https"):
        fetch_url(url)
