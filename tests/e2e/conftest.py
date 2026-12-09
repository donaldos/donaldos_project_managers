"""e2e 공용 fixture — 메일 화면 테스트들이 함께 쓰는 가짜 eml 폴더."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from tests.fakes.clock import FixedClock
from tests.fakes.eml import b_word, eml_bytes, eml_with_attachment, write_eml

MAIL_ME = "me@us.example"  # 가짜 메일의 '내 주소'


@pytest.fixture
def mail_root(tmp_path: Path) -> Path:
    root = tmp_path / "MailBackup"
    when = FixedClock().now() - timedelta(hours=1)

    def put(ref: str, data: bytes) -> None:
        write_eml(root, ref, data, mtime=when)

    # 스레드 1: 고객 질문 → 내 답장 (응답 완료)
    put("Inbox/q.eml", eml_bytes(message_id="<q@x>", subject=b_word("STT 연동 문의")))
    put(
        "Sent/r.eml",
        eml_bytes(
            message_id="<r@x>",
            sender=f"Me <{MAIL_ME}>",
            to="Kim <kim@client.example>",
            subject="Re: " + b_word("STT 연동 문의"),
            date="Thu, 03 Dec 2026 11:00:00 +0900",
            extra=b"In-Reply-To: <q@x>",
        ),
    )
    # 스레드 2: 첨부 있는 받은 메일 (응답 대기)
    put("Inbox/att.eml", eml_with_attachment(f'filename="{b_word("견적서.pdf")}"'))
    # 스레드 3: 3주 전 메일, 다른 보낸 사람
    put(
        "Inbox/old.eml",
        eml_bytes(
            message_id="<old@x>",
            sender=f"{b_word('이대리')} <lee@partner.example>",
            subject=b_word("지난 회의록"),
            date="Thu, 12 Nov 2026 10:00:00 +0900",
        ),
    )
    return root
