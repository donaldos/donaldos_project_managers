"""IMAP 응답 해석 — 서버와 통신하지 않는 순수 함수 (ADR 0011).

- 폴더 이름: IMAP 의 수정 UTF-7 (RFC 3501 5.1.3). 한글 Gmail 라벨도 이 형식으로 오간다
- 응답 문법: 괄호 목록·따옴표 문자열·리터럴({n})·NIL·원자 → 중첩 리스트
- BODYSTRUCTURE → 첨부 메타 (이름·종류·크기·본문 그림 여부). 메일 전체를 받지 않고 알 수 있다.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from urllib.parse import unquote_to_bytes

from dpm.adapters.mail.headers import decode_words
from dpm.domain.mail import Attachment

NO_NAME = "(이름 없음)"
_LITERAL = re.compile(rb"\{(\d+)\+?\}\r\n")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_KOREAN = ("ks_c_5601", "ksc5601", "euc-kr", "euc_kr", "cp949")

Sexp = Any  # bytes | None | list[Sexp]


# ------------------------------------------------------------------ 수정 UTF-7


def utf7_encode(name: str) -> str:
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if run:
            raw = "".join(run).encode("utf-16-be")
            out.append("&" + base64.b64encode(raw).decode().rstrip("=").replace("/", ",") + "-")
            run.clear()

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            run.append(ch)
    flush()
    return "".join(out)


def utf7_decode(name: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(name):
        ch = name[i]
        if ch != "&":
            out.append(ch)
            i += 1
            continue
        end = name.find("-", i)
        if end < 0:  # 형식이 깨진 이름 — 그대로
            out.append(name[i:])
            break
        chunk = name[i + 1 : end]
        if not chunk:
            out.append("&")
        else:
            b64 = chunk.replace(",", "/")
            b64 += "=" * (-len(b64) % 4)
            out.append(base64.b64decode(b64).decode("utf-16-be", errors="replace"))
        i = end + 1
    return "".join(out)


def quote(text: str) -> str:
    """명령 인자용 따옴표 문자열 (공백·특수문자가 든 폴더 이름)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def imap_date(at: datetime) -> str:
    """SEARCH SINCE 용 날짜 (예: 01-Dec-2026). 달 이름은 로캘과 상관없이 영어."""
    return f"{at.day:02d}-{_MONTHS[at.month - 1]}-{at.year}"


# ------------------------------------------------------------------ 응답 문법


def join_response(data: Sequence[Any]) -> bytes:
    """imaplib 응답 목록 → 원래 응답 바이트 (리터럴은 `{n}\\r\\n` + 내용으로 되살린다)."""
    out = b""
    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            out += item[0] + b"\r\n" + item[1]
        else:
            out += item
    return out


def parse_sexp(data: bytes) -> list[Sexp]:
    """응답 바이트 → 최상위 값 목록. 원자·문자열·리터럴은 bytes, NIL 은 None."""
    stack: list[list[Sexp]] = [[]]
    pos, n = 0, len(data)
    while pos < n:
        c = data[pos]
        if c in b" \r\n":
            pos += 1
        elif c == 0x28:  # (
            stack.append([])
            pos += 1
        elif c == 0x29:  # )
            if len(stack) > 1:
                done = stack.pop()
                stack[-1].append(done)
            pos += 1
        elif c == 0x22:  # "
            value, pos = _quoted(data, pos + 1)
            stack[-1].append(value)
        elif c == 0x7B and (m := _LITERAL.match(data, pos)):  # {n}
            start = m.end()
            stack[-1].append(data[start : start + int(m.group(1))])
            pos = start + int(m.group(1))
        else:
            value, pos = _atom(data, pos)
            stack[-1].append(None if value.upper() == b"NIL" else value)
    while len(stack) > 1:  # 닫히지 않은 괄호 — 있는 만큼
        done = stack.pop()
        stack[-1].append(done)
    return stack[0]


def _quoted(data: bytes, pos: int) -> tuple[bytes, int]:
    out = bytearray()
    while pos < len(data):
        c = data[pos]
        if c == 0x5C and pos + 1 < len(data):  # \
            out.append(data[pos + 1])
            pos += 2
        elif c == 0x22:
            return bytes(out), pos + 1
        else:
            out.append(c)
            pos += 1
    return bytes(out), pos


def _atom(data: bytes, pos: int) -> tuple[bytes, int]:
    """공백·괄호 전까지. BODY[HEADER] 처럼 [] 안은 통째로."""
    start, depth = pos, 0
    while pos < len(data):
        c = data[pos]
        if c == 0x5B:  # [
            depth += 1
        elif c == 0x5D:  # ]
            depth = max(0, depth - 1)
        elif depth == 0 and c in b" ()\r\n":
            break
        pos += 1
    return data[start:pos], pos


def text(value: Sexp) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return ""


def number(value: Sexp) -> int:
    t = text(value)
    return int(t) if t.isdigit() else 0


# ------------------------------------------------------------------ LIST·FETCH


def parse_list(data: Sequence[Any]) -> list[tuple[frozenset[str], str]]:
    """LIST 응답 → [(대문자 플래그들, 풀어 쓴 폴더 이름)]."""
    found: list[tuple[frozenset[str], str]] = []
    for item in data:
        if item is None:
            continue
        values = parse_sexp(join_response([item]))
        if len(values) < 3 or not isinstance(values[0], list):
            continue
        flags = frozenset(text(f).upper() for f in values[0])
        found.append((flags, utf7_decode(text(values[2]))))
    return found


def parse_fetch(data: Sequence[Any]) -> dict[int, dict[str, Sexp]]:
    """UID FETCH 응답 → {uid: {항목 이름(대문자): 값}}. BODY.PEEK[...] 는 BODY[...] 로 온다."""
    values = parse_sexp(join_response(data))
    result: dict[int, dict[str, Sexp]] = {}
    for value in values:
        if not isinstance(value, list):
            continue  # 순번(sequence number)
        items: dict[str, Sexp] = {}
        for i in range(0, len(value) - 1, 2):
            items[text(value[i]).upper()] = value[i + 1]
        uid = number(items.get("UID"))
        if uid:
            result[uid] = items
    return result


# ------------------------------------------------------------------ BODYSTRUCTURE


def bodystructure_attachments(bs: Sexp) -> tuple[Attachment, ...]:
    found: list[Attachment] = []
    if isinstance(bs, list):
        _walk(bs, found)
    return tuple(found)


def _walk(bs: list[Sexp], out: list[Attachment]) -> None:
    if bs and isinstance(bs[0], list):  # multipart: 하위 부분들 + subtype + 확장
        for child in bs:
            if not isinstance(child, list):
                break
            _walk(child, out)
        return
    if len(bs) < 7:
        return
    ctype = f"{text(bs[0]).lower()}/{text(bs[1]).lower()}"
    params = _params(bs[2])
    encoding = text(bs[5]).lower()
    size = number(bs[6])
    ext = 8 if ctype.startswith("text/") else 10 if ctype == "message/rfc822" else 7
    disposition = bs[ext + 1] if len(bs) > ext + 1 else None
    kind, dparams = "", {}
    if isinstance(disposition, list) and disposition:
        kind = text(disposition[0]).lower()
        dparams = _params(disposition[1] if len(disposition) > 1 else None)
    name = _param(dparams, "filename") or _param(params, "name")
    if kind != "attachment" and not name:
        return  # 본문
    if encoding == "base64":
        size = size * 3 // 4
    out.append(Attachment(name or NO_NAME, ctype, size, inline=kind != "attachment"))


def _params(value: Sexp) -> dict[str, str]:
    if not isinstance(value, list):
        return {}
    return {text(value[i]).lower(): text(value[i + 1]) for i in range(0, len(value) - 1, 2)}


def _param(params: dict[str, str], name: str) -> str:
    """이름 매개변수 — 그냥 값(RFC 2047 포함), RFC 2231 `name*`, 이어 쓴 `name*0*`·`name*1*`."""
    if params.get(name):
        return decode_words(params[name])
    if params.get(name + "*"):
        return _rfc2231(params[name + "*"])
    pieces = sorted(
        (int(m.group(1)), k)
        for k in params
        if (m := re.fullmatch(re.escape(name) + r"\*(\d+)\*?", k))
    )
    if not pieces:
        return ""
    joined = "".join(params[k] for _, k in pieces)
    if any(k.endswith("*") for _, k in pieces):
        return _rfc2231(joined)
    return decode_words(joined)


def _rfc2231(value: str) -> str:
    charset, _, rest = value.partition("'")
    _, _, encoded = rest.partition("'")
    if not encoded:  # 문자셋 표시 없이 % 인코딩만
        charset, encoded = "utf-8", value
    raw = unquote_to_bytes(encoded)
    name = (charset or "utf-8").lower()
    if name.startswith(_KOREAN):
        return raw.decode("cp949", errors="replace")
    try:
        return raw.decode(name, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")
