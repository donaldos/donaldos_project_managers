"""eml 헤더 읽기 — 한글 인코딩을 견디게.

회사 메일에서 실제로 보이는 경우를 모두 받는다.
- RFC 2047 인코딩 단어: `=?UTF-8?B?...?=`, `=?ks_c_5601-1987?B?...?=`, `=?euc-kr?Q?...?=`
- 인코딩 없이 날바이트로 들어온 헤더: UTF-8, 아니면 CP949
- 접힌 줄(folding), 꺾쇠 없는 Message-ID, 시간대 없는 날짜
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from email.header import decode_header
from email.message import Message
from email.parser import Parser
from email.policy import compat32
from email.utils import getaddresses, parsedate_to_datetime
from typing import BinaryIO

from dpm.domain.mail import Address, MailFolderRole, RawMail

HEAD_MAX_BYTES = 512 * 1024  # 헤더가 이보다 길면 잘라서 읽는다 (본문·첨부는 읽지 않음)
_CHUNK = 16 * 1024
_HEAD_END = re.compile(rb"\r?\n\r?\n")
_ID = re.compile(r"<([^<>\s]+)>")
_FOLD = re.compile(r"\r?\n[ \t]+")
_SPACES = re.compile(r"\s+")

# 한국어 메일이 쓰는 문자셋 이름 → CP949 (EUC-KR 의 상위 집합: '똠' 같은 글자도 읽힌다)
_KOREAN = {"ks_c_5601-1987", "ks_c_5601", "ksc5601", "euc-kr", "euc_kr", "cp949", "uhc", "x-uhc"}


def read_head(fp: BinaryIO, *, max_bytes: int = HEAD_MAX_BYTES) -> bytes:
    """빈 줄(헤더 끝)까지만 읽는다. 첨부가 큰 메일도 앞부분만 읽으므로 빠르다."""
    buf = b""
    while len(buf) < max_bytes:
        chunk = fp.read(_CHUNK)
        if not chunk:
            break
        buf += chunk
        end = _HEAD_END.search(buf)
        if end:
            return buf[: end.start()]
    return buf[:max_bytes]


def parse_head(head: bytes) -> Message:
    """헤더 바이트 → Message. 날바이트 헤더는 UTF-8, 안 되면 CP949 로 푼다."""
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError:
        text = head.decode("cp949", errors="replace")
    return Parser(policy=compat32).parsestr(text, headersonly=True)


def raw(msg: Message, name: str) -> str:
    value = msg.get(name)
    return "" if value is None else _FOLD.sub(" ", str(value))


def decode_words(value: str) -> str:
    """RFC 2047 인코딩 단어를 풀고 공백을 정리한다. 풀 수 없는 글자는 대체 문자."""
    if not value:
        return ""
    try:
        parts = decode_header(value)
    except Exception:  # 형식이 깨진 인코딩 단어 → 원래 글자 그대로
        return _SPACES.sub(" ", value).strip()
    out = []
    for chunk, charset in parts:
        if isinstance(chunk, str):
            out.append(chunk)
        elif charset is None:
            out.append(chunk.decode("raw-unicode-escape", errors="replace"))
        else:
            out.append(_decode_bytes(chunk, charset))
    decoded = _SPACES.sub(" ", "".join(out)).strip()
    # 깨진 인코딩 단어는 빈 값으로 풀린다 → 제목이 사라지지 않게 원래 글자
    return decoded or _SPACES.sub(" ", value).strip()


def _decode_bytes(data: bytes, charset: str) -> str:
    name = charset.lower()
    if name in _KOREAN:
        return data.decode("cp949", errors="replace")
    try:
        return data.decode(name, errors="replace")
    except LookupError:  # 모르는 문자셋 이름
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp949", errors="replace")


def addresses(msg: Message, name: str) -> tuple[Address, ...]:
    """주소 목록. 이름 안의 쉼표가 깨지지 않게 '나눈 뒤' 이름을 푼다."""
    value = raw(msg, name)
    if not value:
        return ()
    result = []
    for display, email in getaddresses([value]):
        email = email.strip().lower()
        label = decode_words(display).strip('"').strip()
        if email or label:
            result.append(Address(email=email, name=label))
    return tuple(result)


def date_utc(msg: Message) -> datetime | None:
    value = raw(msg, "Date").strip()
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:  # 시간대 없는 날짜(-0000 등)는 UTC 로 본다
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def one_id(msg: Message, name: str) -> str:
    value = raw(msg, name).strip()
    found = _ID.search(value)
    if found:
        return found.group(1)
    return value.split()[0].strip("<>") if value else ""


def many_ids(msg: Message, name: str) -> tuple[str, ...]:
    return tuple(_ID.findall(raw(msg, name)))


def raw_mail(head: bytes, *, ref: str, folder: MailFolderRole, size: int) -> RawMail:
    """헤더 바이트 → RawMail (eml 폴더·IMAP 공통). 첨부는 소스가 따로 채운다."""
    msg = parse_head(head)
    senders = addresses(msg, "From")
    return RawMail(
        ref=ref,
        folder=folder,
        message_id=one_id(msg, "Message-ID"),
        subject=decode_words(raw(msg, "Subject")),
        sender=senders[0] if senders else None,
        to=addresses(msg, "To"),
        cc=addresses(msg, "Cc"),
        sent_at=date_utc(msg),
        in_reply_to=one_id(msg, "In-Reply-To"),
        references=many_ids(msg, "References"),
        size=size,
    )
