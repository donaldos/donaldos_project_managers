"""eml 본문 글자 꺼내기 — 화면에 보여 줄 때만 쓰고 저장하지 않는다 (데이터 원칙 3).

- text/plain 이 있으면 그것, 없으면 text/html 에서 태그를 뺀 글자.
- HTML 은 그대로 화면에 넣지 않는다 (스크립트·추적 이미지·스타일 차단). 글자로만.
- 문자셋 이름이 틀리거나 한국어 문자셋(ks_c_5601·euc-kr)이면 CP949 로 다시 시도.
"""

from __future__ import annotations

import re
from email import policy
from email.message import EmailMessage, MIMEPart
from email.parser import BytesParser
from html import unescape
from html.parser import HTMLParser

from dpm.domain.mail_query import MailBody

TEXT_MAX = 50_000
_KOREAN = ("ks_c_5601", "ksc5601", "euc-kr", "euc_kr", "cp949")
_BLANKS = re.compile(r"\n[ \t]*\n(?:[ \t]*\n)+")


def extract_body(data: bytes, *, max_chars: int = TEXT_MAX) -> MailBody:
    msg = BytesParser(policy=policy.default).parsebytes(data)
    assert isinstance(msg, EmailMessage)
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return MailBody("")
    text = _decode(part)
    from_html = part.get_content_subtype() == "html"
    if from_html:
        text = html_to_text(text)
    text = _BLANKS.sub("\n\n", text.replace("\r\n", "\n")).strip()
    if len(text) > max_chars:
        return MailBody(text[:max_chars], truncated=True, from_html=from_html)
    return MailBody(text, from_html=from_html)


def _decode(part: MIMEPart) -> str:
    raw = part.get_payload(decode=True)
    if not isinstance(raw, bytes):
        return str(part.get_payload())
    charset = (part.get_content_charset() or "utf-8").lower()
    if charset.startswith(_KOREAN):
        return raw.decode("cp949", errors="replace")
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:  # 모르는 문자셋 이름
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("cp949", errors="replace")


class _TextOnly(HTMLParser):
    """태그를 빼고 글자만. 줄을 바꾸는 태그는 줄바꿈으로, script·style 은 통째로 뺀다."""

    BREAKS = frozenset({"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table", "hr"})
    SKIP = frozenset({"script", "style", "head", "title"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BREAKS:
            self.out.append("\n")
        elif tag == "td":
            self.out.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    parser = _TextOnly()
    parser.feed(html)
    parser.close()
    lines = [" ".join(line.split()) for line in unescape("".join(parser.out)).splitlines()]
    return "\n".join(lines)
