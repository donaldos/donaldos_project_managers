"""메일 수집 결과를 담는 값 객체 (2-1).

메일 소스(eml 폴더·IMAP 등)가 돌려주는 '헤더 수준' 정보만 다룬다. 본문은 여기 없다 —
원문은 소스에 그대로 두고 `ref` 로 다시 연다 (데이터 원칙 3, ADR 0009).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class MailFolderRole(StrEnum):
    """수집하는 폴더의 역할. 휴지통 등 그 밖의 폴더는 읽지 않는다 (ADR 0009)."""

    INBOX = "inbox"
    SENT = "sent"

    @property
    def label(self) -> str:
        return {"inbox": "받은편지함", "sent": "보낸편지함"}[self.value]


@dataclass(frozen=True, slots=True)
class Address:
    """메일 주소 하나. email 은 소문자로 정리돼 있다 (비어 있을 수 있음)."""

    email: str
    name: str = ""

    def __str__(self) -> str:
        return f"{self.name} <{self.email}>" if self.name else self.email


@dataclass(frozen=True, slots=True)
class Attachment:
    """첨부 메타데이터만 (내용은 원문에). size 는 바이트, 인코딩 전 크기의 근사값."""

    filename: str
    content_type: str = "application/octet-stream"
    size: int = 0
    inline: bool = False  # 본문에 끼워 넣은 그림(서명 이미지 등)


@dataclass(frozen=True, slots=True)
class RawMail:
    """소스에서 읽은 메일 한 통의 헤더.

    ref: 소스 안에서 이 메일을 다시 찾는 위치 (eml_dir 은 루트 기준 상대 경로, '/' 구분).
    message_id 등 ID 는 꺾쇠(<>)를 뗀 값. 헤더가 없으면 빈 값.
    sent_at 은 UTC. 헤더 날짜가 없거나 읽을 수 없으면 None.
    """

    ref: str
    folder: MailFolderRole
    message_id: str
    subject: str
    sender: Address | None
    to: tuple[Address, ...] = ()
    cc: tuple[Address, ...] = ()
    sent_at: datetime | None = None
    in_reply_to: str = ""
    references: tuple[str, ...] = ()
    size: int = 0
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class Skipped:
    """읽지 못하고 건너뛴 항목 (수집 전체는 계속한다)."""

    ref: str
    reason: str


@dataclass(frozen=True, slots=True)
class FetchBatch:
    """한 번의 수집 결과.

    cursor: 다음 수집에 그대로 넘길 위치 (소스마다 형식이 다른 불투명 문자열).
    more: 한도(limit)에 걸려 아직 읽을 것이 남았는지.
    """

    mails: tuple[RawMail, ...]
    cursor: str | None
    more: bool = False
    skipped: tuple[Skipped, ...] = ()


@dataclass(frozen=True, slots=True)
class FolderStat:
    role: MailFolderRole
    location: str | None  # 찾은 폴더 이름 (없으면 None)
    count: int = 0


@dataclass(frozen=True, slots=True)
class SourceProbe:
    """`dpm doctor` 용 읽기 전용 점검 결과. 아무것도 저장하지 않는다."""

    folders: tuple[FolderStat, ...]
    recent: int  # 첫 수집 기간 안의 수 (파일 시각 기준 대략값)
    newest_at: datetime | None
    sample_ok: bool  # 가장 최근 메일 하나의 헤더를 읽을 수 있었는지
    notes: tuple[str, ...] = field(default=())

    @property
    def total(self) -> int:
        return sum(f.count for f in self.folders)
