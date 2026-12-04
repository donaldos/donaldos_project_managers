"""테스트용 eml 파일 만들기 — 실제 메일 대신 임시 폴더에 가짜 메일을 쓴다."""

from __future__ import annotations

import base64
import os
from datetime import datetime
from pathlib import Path

CRLF = b"\r\n"


def b_word(text: str, charset: str = "UTF-8") -> str:
    """RFC 2047 B 인코딩 단어. charset 이 ks_c_5601-1987 이면 CP949 바이트로."""
    codec = "cp949" if charset.lower().startswith(("ks_c", "euc")) else charset
    return f"=?{charset}?B?{base64.b64encode(text.encode(codec)).decode()}?="


def eml_bytes(
    *,
    subject: str = b_word("프로젝트 회의"),
    sender: str = "Kim <kim@client.example>",
    to: str = "me@us.example",
    cc: str = "",
    date: str = "Thu, 03 Dec 2026 10:00:00 +0900",
    message_id: str = "<m1@client.example>",
    extra: bytes = b"",
    body: bytes = b"hello",
) -> bytes:
    """헤더 값은 '이미 인코딩된' 형태로 넘긴다 (실제 메일처럼)."""
    lines = [
        b"From: " + sender.encode(),
        b"To: " + to.encode(),
        b"Subject: " + subject.encode(),
        b"MIME-Version: 1.0",
        b"Content-Type: text/plain; charset=utf-8",
    ]
    if cc:
        lines.append(b"Cc: " + cc.encode())
    if date:
        lines.append(b"Date: " + date.encode())
    if message_id:
        lines.append(b"Message-ID: " + message_id.encode())
    head = CRLF.join(lines)
    if extra:
        head += CRLF + extra
    return head + CRLF + CRLF + body + CRLF


def eml_with_attachment(filename_header: str, data: bytes = b"PDFDATA" * 100) -> bytes:
    """첨부 하나 + 본문 그림(inline) 하나가 있는 multipart 메일.

    filename_header 는 이미 인코딩된 값 (예: 'filename="=?UTF-8?B?...?="').
    """
    body = CRLF.join(
        [
            b"--B",
            b"Content-Type: text/plain; charset=utf-8",
            b"",
            b"see attached",
            b"--B",
            b"Content-Type: image/png",
            b'Content-Disposition: inline; filename="logo.png"',
            b"Content-Transfer-Encoding: base64",
            b"",
            base64.b64encode(b"PNG" * 10),
            b"--B",
            b"Content-Type: application/pdf",
            b"Content-Disposition: attachment; " + filename_header.encode(),
            b"Content-Transfer-Encoding: base64",
            b"",
            base64.b64encode(data),
            b"--B--",
        ]
    )
    head = eml_bytes(body=b"").split(CRLF + CRLF)[0]
    head = head.replace(
        b"Content-Type: text/plain; charset=utf-8", b'Content-Type: multipart/mixed; boundary="B"'
    )
    return head + CRLF + CRLF + body + CRLF


def write_eml(root: Path, ref: str, data: bytes, *, mtime: datetime) -> Path:
    """root/ref 에 쓰고 파일 수정 시각을 mtime 으로 맞춘다."""
    path = root / ref
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stamp = mtime.timestamp()
    os.utime(path, (stamp, stamp))
    return path
