"""iCalendar(RFC 5545) 해석 — 통신하지 않는 순수 함수 (ADR 0012).

필요한 만큼만 읽는다: 캘린더 이름(X-WR-CALNAME)·기본 시간대, VEVENT 의 제목·장소·시작·끝·
반복(RRULE·EXDATE·RECURRENCE-ID)·상태. 알림(VALARM)·시간대 정의(VTIMEZONE)는 건너뛴다
— 시간대는 TZID 이름(IANA)을 zoneinfo 로 푼다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DURATION = re.compile(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
# Outlook 등이 쓰는 Windows 시간대 이름 중 흔한 것
_WINDOWS_TZ = {"korea standard time": "Asia/Seoul", "tokyo standard time": "Asia/Tokyo"}


@dataclass(frozen=True, slots=True)
class Prop:
    name: str  # 대문자
    params: dict[str, str]  # 이름 대문자
    value: str


@dataclass(slots=True)
class Component:
    props: dict[str, list[Prop]] = field(default_factory=dict)

    def first(self, name: str) -> Prop | None:
        found = self.props.get(name)
        return found[0] if found else None

    def all(self, name: str) -> list[Prop]:
        return self.props.get(name, [])

    def text(self, name: str) -> str:
        prop = self.first(name)
        return unescape(prop.value) if prop else ""


@dataclass(slots=True)
class Calendar:
    name: str = ""
    timezone: str = ""
    events: list[Component] = field(default_factory=list)


def parse_calendar(data: bytes) -> Calendar:
    text = data.decode("utf-8", errors="replace").lstrip("﻿")
    cal = Calendar()
    stack: list[str] = []
    current: Component | None = None
    for line in unfold(text):
        prop = parse_line(line)
        if prop is None:
            continue
        if prop.name == "BEGIN":
            stack.append(prop.value.upper())
            if stack == ["VCALENDAR", "VEVENT"]:
                current = Component()
        elif prop.name == "END":
            if stack and stack[-1] == "VEVENT" and current is not None and len(stack) == 2:
                cal.events.append(current)
                current = None
            if stack:
                stack.pop()
        elif stack == ["VCALENDAR", "VEVENT"] and current is not None:
            current.props.setdefault(prop.name, []).append(prop)
        elif stack == ["VCALENDAR"]:
            if prop.name == "X-WR-CALNAME":
                cal.name = unescape(prop.value)
            elif prop.name == "X-WR-TIMEZONE":
                cal.timezone = prop.value.strip()
    if not stack and not cal.events and "BEGIN:VCALENDAR" not in text.upper():
        raise ValueError("iCalendar 형식이 아닙니다")
    return cal


def unfold(text: str) -> list[str]:
    """줄 접기(다음 줄이 공백·탭으로 시작) 풀기."""
    lines: list[str] = []
    for raw in re.split(r"\r\n|\n|\r", text):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def parse_line(line: str) -> Prop | None:
    """'NAME;P1=a;P2="b:c":값' → Prop. 따옴표 안의 ':' ';' 는 값의 일부."""
    in_quote = False
    cut = -1
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == ":" and not in_quote:
            cut = i
            break
    if cut < 0:
        return None
    head, value = line[:cut], line[cut + 1 :]
    parts = _split_params(head)
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, val = part.partition("=")
        params[key.upper()] = val.strip('"')
    return Prop(parts[0].upper(), params, value)


def _split_params(head: str) -> list[str]:
    parts, buf, in_quote = [], "", False
    for ch in head:
        if ch == '"':
            in_quote = not in_quote
        if ch == ";" and not in_quote:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    parts.append(buf)
    return parts


def unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def zone(name: str, default: tzinfo) -> tzinfo:
    """TZID → 시간대. 모르는 이름이면 기본 시간대."""
    key = name.strip().strip('"')
    if not key:
        return default
    key = _WINDOWS_TZ.get(key.lower(), key)
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError):
        return default


def parse_when(prop: Prop, default: tzinfo) -> date | datetime:
    """DTSTART·DTEND·RECURRENCE-ID·EXDATE 값 하나. 'Z' 는 UTC, TZID 는 그 시간대, 없으면 기본."""
    return parse_when_value(prop.value.split(",")[0], prop.params, default)


def parse_when_value(value: str, params: dict[str, str], default: tzinfo) -> date | datetime:
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d").date()
    if value.endswith("Z"):
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    naive = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    return naive.replace(tzinfo=zone(params.get("TZID", ""), default))


def parse_duration(value: str) -> timedelta:
    m = _DURATION.fullmatch(value.strip())
    if not m:
        raise ValueError(f"기간 형식 오류: {value}")
    sign, w, d, h, mi, s = m.groups()
    delta = timedelta(
        weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0),
        seconds=int(s or 0),
    )  # fmt: skip
    return -delta if sign == "-" else delta
