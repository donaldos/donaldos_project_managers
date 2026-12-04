"""메일 소스 포트 — 메일함을 '읽기만' 한다 (데이터·보안 원칙 6)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from dpm.domain.mail import FetchBatch, SourceProbe
from dpm.domain.mail_query import MailBody


class MailSource(Protocol):
    @property
    def name(self) -> str:
        """설정의 계정 이름."""
        ...

    def fetch(
        self,
        cursor: str | None,
        *,
        now: datetime,
        not_before: datetime | None = None,
        limit: int = 500,
    ) -> FetchBatch:
        """cursor 다음부터 새 메일을 최대 limit 통 읽는다.

        cursor 가 None 이면 처음부터. not_before 보다 오래된 메일(헤더 날짜 기준)은 건너뛴다.
        돌려준 `FetchBatch.cursor` 를 저장해 두었다가 다음에 넘긴다.
        소스 전체를 읽을 수 없으면 `MailSourceError`, 메일 하나의 문제는 `skipped` 로 보고한다.
        """
        ...

    def original(self, ref: str) -> bytes:
        """원문 그대로 (eml). 없거나 소스 밖을 가리키면 `MailSourceError`."""
        ...

    def body(self, ref: str) -> MailBody:
        """원문에서 본문 글자를 읽는다 (저장하지 않음). HTML 메일은 태그를 뺀 글자."""
        ...

    def probe(self, *, now: datetime, recent_days: int) -> SourceProbe:
        """점검용 요약 (폴더별 수, 최근 수, 샘플 헤더 읽기). 아무것도 바꾸지 않는다."""
        ...
