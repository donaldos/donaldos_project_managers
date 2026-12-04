"""저장된 메일·스레드·계정 수집 상태 (2-2). 본문은 저장하지 않는다 (데이터 원칙 3).

- 같은 메일은 Message-ID 하나로 한 번만 저장한다 (계정·폴더가 달라도).
- Message-ID 가 없는 메일은 (계정, 원문 위치)로 만든 대체 ID 를 쓴다.
- 방향: 보낸편지함에 있거나 보낸 사람이 '내 주소'면 보낸 메일(out), 아니면 받은 메일(in).
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from dpm.domain.mail import Address, Attachment, MailFolderRole, RawMail

NO_ID_PREFIX = "no-id:"


class MailDirection(StrEnum):
    IN = "in"
    OUT = "out"

    @property
    def label(self) -> str:
        return {"in": "받음", "out": "보냄"}[self.value]


def direction_of(raw: RawMail, my_addresses: Collection[str]) -> MailDirection:
    """my_addresses 는 소문자 주소 모음."""
    if raw.folder is MailFolderRole.SENT:
        return MailDirection.OUT
    if raw.sender is not None and raw.sender.email in my_addresses:
        return MailDirection.OUT
    return MailDirection.IN


def message_key(raw: RawMail, account: str) -> str:
    """중복 판단 열쇠. Message-ID 가 없으면 원문 위치로 대체 ID 를 만든다."""
    if raw.message_id:
        return raw.message_id
    digest = hashlib.sha256(f"{account}\n{raw.ref}".encode()).hexdigest()[:32]
    return NO_ID_PREFIX + digest


@dataclass(frozen=True, slots=True)
class Mail:
    """저장된 메일 한 통 (헤더·첨부 메타·원문 위치)."""

    id: str
    account: str
    source_ref: str
    folder: MailFolderRole
    direction: MailDirection
    message_id: str
    thread_id: str
    subject: str
    sender: Address | None
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    sent_at: datetime | None
    in_reply_to: str
    references: tuple[str, ...]
    size: int
    attachments: tuple[Attachment, ...]
    fetched_at: datetime

    @classmethod
    def from_raw(
        cls,
        raw: RawMail,
        *,
        id: str,
        account: str,
        thread_id: str,
        direction: MailDirection,
        fetched_at: datetime,
    ) -> Mail:
        return cls(
            id=id,
            account=account,
            source_ref=raw.ref,
            folder=raw.folder,
            direction=direction,
            message_id=message_key(raw, account),
            thread_id=thread_id,
            subject=raw.subject,
            sender=raw.sender,
            to=raw.to,
            cc=raw.cc,
            sent_at=raw.sent_at,
            in_reply_to=raw.in_reply_to,
            references=raw.references,
            size=raw.size,
            attachments=raw.attachments,
            fetched_at=fetched_at,
        )

    @property
    def at(self) -> datetime:
        """정렬·표시용 시각: 메일 날짜, 없으면 수집 시각."""
        return self.sent_at or self.fetched_at


@dataclass(frozen=True, slots=True)
class MailThread:
    id: str
    subject_key: str
    first_at: datetime
    last_at: datetime
    mail_count: int = 1

    def with_mail(self, at: datetime) -> MailThread:
        return replace(
            self,
            first_at=min(self.first_at, at),
            last_at=max(self.last_at, at),
            mail_count=self.mail_count + 1,
        )


@dataclass(frozen=True, slots=True)
class MailAccountState:
    """계정별 수집 상태. 계정 정의(경로 등)는 설정 파일에, 여기는 '어디까지 읽었나' 만."""

    name: str
    first_fetch_at: datetime  # 첫 수집 기간(initial_days)의 기준 — 한 번 정하면 그대로
    cursor: str | None = None
    last_fetch_at: datetime | None = None

    def advanced(self, cursor: str | None, at: datetime) -> MailAccountState:
        return replace(self, cursor=cursor, last_fetch_at=at)
