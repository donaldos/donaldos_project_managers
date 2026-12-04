"""eml 첨부 메타데이터 — 이름·종류·크기만. 내용은 풀지(디코딩하지) 않는다.

메일 전체를 읽어야 해서 헤더보다 느리다. 수집할 메일에만 쓴다.
"""

from __future__ import annotations

from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from typing import BinaryIO

from dpm.adapters.mail.headers import decode_words
from dpm.domain.mail import Attachment

NO_NAME = "(이름 없음)"


def read_attachments(fp: BinaryIO) -> tuple[Attachment, ...]:
    msg = BytesParser(policy=policy.default).parse(fp)
    found: list[Attachment] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        disposition = part.get_content_disposition()
        name = _filename(part)
        if disposition != "attachment" and not name:
            continue  # 본문(text/plain·text/html)
        found.append(
            Attachment(
                filename=name or NO_NAME,
                content_type=part.get_content_type(),
                size=_size(part),
                inline=disposition != "attachment",
            )
        )
    return tuple(found)


def _filename(part: Message | EmailMessage) -> str:
    try:
        name = part.get_filename()
    except Exception:  # 형식이 깨진 매개변수 → 원래 글자로 다시 시도
        name = part.get_param("name", header="content-type")  # type: ignore[assignment]
    if not name:
        return ""
    return decode_words(str(name))


def _size(part: Message | EmailMessage) -> int:
    payload = part.get_payload(decode=False)
    if not isinstance(payload, str):
        return 0
    if (part.get("Content-Transfer-Encoding") or "").strip().lower() == "base64":
        compact = "".join(payload.split()).rstrip("=")
        return len(compact) * 3 // 4
    return len(payload.encode("utf-8", errors="replace"))
