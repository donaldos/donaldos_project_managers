"""메일 본문 나누기 — 화면에서 접고 펼칠 수 있게 앞부분·나머지·인용된 이전 메일로 가른다.

순수 함수만 둔다. 본문은 저장하지 않으므로(데이터 원칙 3) 볼 때마다 계산한다.

- 인용: 회신 아래에 붙는 이전 메일. 다음 중 가장 먼저 나오는 곳부터 끝까지로 본다.
  - 구분선: `-----Original Message-----`, `----- 원본 메시지 -----` 같은 줄
  - 머리글 묶음: `From:`/`보낸 사람:` 줄 아래 몇 줄 안에
    `Sent:`/`Date:`/`보낸 날짜:` 와 `Subject:`/`제목:` 이 있는 곳
  - 작성자 줄: `On ... wrote:`, `...님이 작성:`
  - 끝까지 `>` 로 시작하는 줄만 이어지는 묶음 (빈 줄은 무시)
  - 전달(Forwarded message)은 인용으로 보지 않는다 — 전달한 내용이 본문인 경우가 많다
- 인용 위에 아무 글도 없으면(내용 없이 전달·인용만 한 메일) 나누지 않는다.
- 앞부분: 인용을 뺀 본문이 길면 앞 `HEAD_LINES` 줄(또는 `HEAD_CHARS` 자)까지만 먼저 보이고
  나머지는 접는다.
  나머지가 조금뿐이면(`MIN_REST_LINES` 줄 미만이고 `MIN_REST_CHARS` 자 미만) 접지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEAD_LINES = 20
HEAD_CHARS = 1500
MIN_REST_LINES = 5
MIN_REST_CHARS = 300
_HEADER_WINDOW = 6  # 머리글 묶음: From 줄부터 이 줄 수 안에서 날짜·제목 줄을 찾는다

_SEPARATOR = re.compile(
    r"^\s*-{2,}\s*(original message|원본\s*메시지|원본\s*메일|원래\s*메시지)\s*-{2,}\s*$",
    re.IGNORECASE,
)
_ATTRIBUTION = re.compile(
    r"^\s*(on\s.+\swrote:|.+님이\s*작성(했습니다)?\s*[:.]?)\s*$", re.IGNORECASE
)
_FROM = re.compile(r"^\s*\**\s*(from|보낸\s*사람|발신자?)\s*\**\s*:", re.IGNORECASE)
_DATE = re.compile(
    r"^\s*\**\s*(sent|date|보낸\s*날짜|날짜|발송\s*일시?|보낸\s*시간)\s*\**\s*:", re.IGNORECASE
)
_SUBJECT = re.compile(r"^\s*\**\s*(subject|제목)\s*\**\s*:", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class BodyParts:
    """화면에 보일 본문 조각. `rest`·`quoted` 가 비어 있으면 접을 것이 없다."""

    head: str
    rest: str = ""
    quoted: str = ""

    @property
    def rest_lines(self) -> int:
        return _count_lines(self.rest)

    @property
    def quoted_lines(self) -> int:
        return _count_lines(self.quoted)


def split_body(text: str) -> BodyParts:
    lines = text.splitlines()
    cut = _quote_start(lines)
    quoted = ""
    if cut is not None and "\n".join(lines[:cut]).strip():
        quoted = "\n".join(lines[cut:]).strip("\n")
        lines = lines[:cut]
    main = "\n".join(lines).strip("\n")
    head, rest = _fold(main)
    return BodyParts(head=head, rest=rest, quoted=quoted)


def _quote_start(lines: list[str]) -> int | None:
    for i, line in enumerate(lines):
        if _SEPARATOR.match(line) or _ATTRIBUTION.match(line) or _is_header_block(lines, i):
            return i
    return _trailing_quote(lines)


def _is_header_block(lines: list[str], i: int) -> bool:
    if not _FROM.match(lines[i]):
        return False
    window = lines[i + 1 : i + _HEADER_WINDOW]
    return any(_DATE.match(x) for x in window) and any(_SUBJECT.match(x) for x in window)


def _trailing_quote(lines: list[str]) -> int | None:
    """끝까지 `>` 줄만 이어지는 묶음의 시작 (그런 줄이 2개 이상일 때만)."""
    start: int | None = None
    count = 0
    for i in range(len(lines) - 1, -1, -1):
        stripped = lines[i].strip()
        if not stripped:
            continue
        if not stripped.startswith(">"):
            break
        start, count = i, count + 1
    return start if count >= 2 else None


def _fold(main: str) -> tuple[str, str]:
    lines = main.split("\n")
    cut, size = 0, 0
    while cut < len(lines) and cut < HEAD_LINES and size + len(lines[cut]) <= HEAD_CHARS:
        size += len(lines[cut]) + 1
        cut += 1
    cut = max(cut, 1)  # 첫 줄이 아주 길어도 한 줄은 보인다
    rest_lines = lines[cut:]
    rest = "\n".join(rest_lines).strip("\n")
    if not rest or (len(rest_lines) < MIN_REST_LINES and len(rest) < MIN_REST_CHARS):
        return main, ""
    return "\n".join(lines[:cut]).rstrip("\n"), rest


def _count_lines(text: str) -> int:
    return len(text.split("\n")) if text else 0
