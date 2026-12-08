"""테스트용 iCalendar 문서 — 구글 캘린더가 주는 .ics 와 같은 모양."""

from __future__ import annotations

HEAD = """BEGIN:VCALENDAR
PRODID:-//Google Inc//Google Calendar 70.9054//EN
VERSION:2.0
CALSCALE:GREGORIAN
METHOD:PUBLISH
X-WR-CALNAME:페르소나에이아이 업무대시보드
X-WR-TIMEZONE:Asia/Seoul
BEGIN:VTIMEZONE
TZID:Asia/Seoul
BEGIN:STANDARD
TZOFFSETFROM:+0900
TZOFFSETTO:+0900
TZNAME:KST
DTSTART:19700101T000000
END:STANDARD
END:VTIMEZONE
"""
TAIL = "END:VCALENDAR\n"


def event(*lines: str, uid: str = "e1@google.com") -> str:
    body = "\n".join(lines)
    return f"BEGIN:VEVENT\nUID:{uid}\n{body}\nEND:VEVENT\n"


def ics(*events: str, head: str = HEAD) -> bytes:
    text = head + "".join(events) + TAIL
    return text.replace("\n", "\r\n").encode()
