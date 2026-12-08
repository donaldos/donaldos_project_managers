"""IMAP 연결 — 표준 라이브러리 imaplib 를 감싼다 (ADR 0011). 메일함은 읽기만 한다.

- 폴더는 항상 EXAMINE(읽기 전용)으로 연다. 본문은 BODY.PEEK 로 받아 '읽음' 표시도 남기지 않는다.
- imaplib·소켓·SSL 오류는 `MailSourceError` 로 감싼다. 메시지에 비밀번호를 넣지 않는다.
- `ImapConnection` 은 소스가 쓰는 만큼만 정의한 연결 규격이다. 테스트는 가짜 연결을 쓴다.
"""

from __future__ import annotations

import contextlib
import imaplib
import ssl
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from dpm.adapters.mail.imap_proto import Sexp, parse_fetch, parse_list, quote, utf7_encode
from dpm.core.errors import MailSourceError

IMAPS_PORT = 993
TIMEOUT_S = 30


@dataclass(frozen=True, slots=True)
class FolderInfo:
    name: str  # 풀어 쓴 이름 (예: '[Gmail]/보낸편지함', '페르소나에이아이')
    flags: frozenset[str]  # 대문자 (예: '\\SENT', '\\NOSELECT')


@dataclass(frozen=True, slots=True)
class FolderState:
    validity: int  # UIDVALIDITY — 바뀌면 예전 UID 는 다른 메일을 가리킬 수 있다
    exists: int  # 메일 수


class ImapConnection(Protocol):
    def capabilities(self) -> frozenset[str]: ...

    def folders(self) -> list[FolderInfo]: ...

    def examine(self, folder: str) -> FolderState:
        """읽기 전용으로 연다. 이후 search·fetch 는 이 폴더에서."""
        ...

    def search(self, *criteria: str) -> list[int]:
        """UID SEARCH (예: 'UID', '5:*' / 'SINCE', '01-Dec-2026' / 'ALL'). 오름차순 UID."""
        ...

    def fetch(self, uids: Sequence[int], items: str) -> dict[int, dict[str, Sexp]]:
        """UID FETCH → {uid: {항목: 값}}."""
        ...

    def close(self) -> None: ...


class ImaplibConnection:
    def __init__(self, imap: imaplib.IMAP4) -> None:
        self._imap = imap

    @classmethod
    def open(
        cls, host: str, user: str, password: str, *, port: int = IMAPS_PORT
    ) -> ImaplibConnection:
        try:
            imap = imaplib.IMAP4_SSL(host, port, timeout=TIMEOUT_S)
        except (OSError, imaplib.IMAP4.error) as exc:
            raise MailSourceError(f"메일 서버에 연결할 수 없습니다: {host} ({exc})") from exc
        try:
            imap.login(user, password)
        except (OSError, imaplib.IMAP4.error) as exc:
            _logout(imap)
            raise MailSourceError(
                f"메일 서버 로그인 실패: {user} — 주소와 비밀번호를 확인하세요 "
                "(Gmail 은 2단계 인증 뒤 만든 '앱 비밀번호')"
            ) from exc
        return cls(imap)

    def capabilities(self) -> frozenset[str]:
        _, data = self._call(self._imap.capability)
        caps = b" ".join(d for d in data if isinstance(d, bytes)).decode(errors="replace")
        return frozenset(caps.upper().split())

    def folders(self) -> list[FolderInfo]:
        _, data = self._call(self._imap.list)
        return [FolderInfo(name, flags) for flags, name in parse_list(data)]

    def examine(self, folder: str) -> FolderState:
        _, data = self._call(lambda: self._imap.select(quote(utf7_encode(folder)), readonly=True))
        exists = int(data[0]) if data and isinstance(data[0], bytes) and data[0].isdigit() else 0
        _, validity = self._imap.response("UIDVALIDITY")
        value = validity[-1] if validity else None
        if not isinstance(value, bytes) or not value.isdigit():
            raise MailSourceError(f"폴더 상태(UIDVALIDITY)를 알 수 없습니다: {folder}")
        return FolderState(int(value), exists)

    def search(self, *criteria: str) -> list[int]:
        _, data = self._call(lambda: self._imap.uid("SEARCH", *criteria))
        words = b" ".join(d for d in data if isinstance(d, bytes)).split()
        return sorted(int(w) for w in words if w.isdigit())

    def fetch(self, uids: Sequence[int], items: str) -> dict[int, dict[str, Sexp]]:
        if not uids:
            return {}
        uid_set = ",".join(str(u) for u in uids)
        _, data = self._call(lambda: self._imap.uid("FETCH", uid_set, items))
        return parse_fetch(data)

    def close(self) -> None:
        _logout(self._imap)

    def _call(self, command: Callable[[], tuple[str, list[Any]]]) -> tuple[str, list[Any]]:
        try:
            typ, data = command()
        except (OSError, ssl.SSLError, imaplib.IMAP4.error) as exc:
            raise MailSourceError(f"메일 서버 오류: {exc}") from exc
        if typ != "OK":
            detail = b" ".join(d for d in data if isinstance(d, bytes)).decode(errors="replace")
            raise MailSourceError(f"메일 서버가 요청을 거절했습니다: {detail or typ}")
        return typ, data


def _logout(imap: imaplib.IMAP4) -> None:
    with contextlib.suppress(OSError, imaplib.IMAP4.error):
        imap.logout()
