"""메일 스레드 묶기 규칙 (2-2).

1. 헤더 우선: In-Reply-To·References 에 있는 메일이 이미 있으면 그 스레드.
2. 늦게 온 원글: 이미 저장된 메일이 이 메일에 답장한 것이면 그 스레드.
3. 제목 보조: 'Re:'·'회신:' 같은 답장·전달 표시가 있는 메일만, 같은 제목 열쇠의 최근 스레드.
   (표시 없는 '회의록' 같은 흔한 제목끼리는 묶지 않는다)
4. 모두 없으면 새 스레드.
"""

from __future__ import annotations

import re
from datetime import timedelta

# 제목 보조로 묶을 때 마지막 메일과의 최대 간격
SUBJECT_WINDOW = timedelta(days=60)

# 콜론은 반각(:)·전각(U+FF1A) 둘 다 — 한국어 입력기에서 전각이 섞여 들어온다
_COLONS = ":\N{FULLWIDTH COLON}"
_PREFIX = re.compile(
    r"^\s*(?:re|fw|fwd|aw|wg|sv|회신|답장|답변|전달)\s*(?:\[\d+\]|\(\d+\))?\s*"
    f"[{_COLONS}]"
    r"\s*",
    re.IGNORECASE,
)
_SPACES = re.compile(r"\s+")


def strip_prefixes(subject: str) -> tuple[str, bool]:
    """앞의 답장·전달 표시를 모두 떼고 (남은 제목, 뗀 것이 있었는지)."""
    rest, found = subject, False
    while True:
        cut = _PREFIX.sub("", rest, count=1)
        if cut == rest:
            return rest.strip(), found
        rest, found = cut, True


def subject_key(subject: str) -> str:
    """같은 대화인지 비교할 제목 열쇠: 표시 제거, 공백 정리, 대소문자 무시."""
    rest, _ = strip_prefixes(subject)
    return _SPACES.sub(" ", rest).strip().casefold()


def is_reply_or_forward(subject: str) -> bool:
    return strip_prefixes(subject)[1]


def parent_ids(in_reply_to: str, references: tuple[str, ...]) -> list[str]:
    """찾아볼 원글 ID 순서: In-Reply-To, 그다음 References 의 가까운 것부터. 중복 제거."""
    ordered = [in_reply_to, *reversed(references)]
    seen: dict[str, None] = {}
    for mid in ordered:
        if mid:
            seen.setdefault(mid, None)
    return list(seen)
