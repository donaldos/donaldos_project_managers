"""가짜 IMAP 서버 — 실제 메일 서버 대신 메모리 속 폴더로 `ImapConnection` 규격을 흉내 낸다.

읽기 전용 확인용으로 받은 FETCH 항목을 모두 기록한다 (BODY.PEEK 만 써야 한다).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from dpm.adapters.mail.imap_client import FolderInfo, FolderState
from dpm.adapters.mail.imap_proto import Sexp
from dpm.core.errors import MailSourceError

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass
class FakeMessage:
    data: bytes
    date: datetime  # 서버가 받은 날짜 (SEARCH SINCE 기준)
    thread: str = ""  # X-GM-THRID
    bodystructure: Sexp = None


@dataclass
class FakeFolder:
    validity: int = 1
    flags: frozenset[str] = frozenset()
    messages: dict[int, FakeMessage] = field(default_factory=dict)
    next_uid: int = 1


class FakeImapServer:
    def __init__(self, *, gmail: bool = True) -> None:
        self.gmail = gmail
        self.folders: dict[str, FakeFolder] = {}
        self.fetch_items: list[str] = []
        self.opened = 0
        self.closed = 0
        self.fail_login = False

    def folder(self, name: str, *, flags: Sequence[str] = (), validity: int = 1) -> FakeFolder:
        found = self.folders.setdefault(name, FakeFolder(validity, frozenset(flags)))
        return found

    def add(
        self,
        folder: str,
        data: bytes,
        *,
        date: datetime,
        thread: str = "",
        bodystructure: Sexp = None,
    ) -> int:
        box = self.folder(folder)
        uid = box.next_uid
        box.next_uid += 1
        box.messages[uid] = FakeMessage(data, date, thread, bodystructure)
        return uid

    def rebuild(self, folder: str) -> None:
        """메일함 재구성: UIDVALIDITY 가 바뀌고 UID 가 1부터 다시 매겨진다."""
        box = self.folders[folder]
        messages = list(box.messages.values())
        box.validity += 1
        box.messages = {i + 1: m for i, m in enumerate(messages)}
        box.next_uid = len(messages) + 1

    def connect(self) -> FakeImapConnection:
        if self.fail_login:
            raise MailSourceError("메일 서버 로그인 실패: 가짜")
        self.opened += 1
        return FakeImapConnection(self)


class FakeImapConnection:
    def __init__(self, server: FakeImapServer) -> None:
        self._server = server
        self._current: FakeFolder | None = None

    def capabilities(self) -> frozenset[str]:
        caps = {"IMAP4REV1", "IDLE"}
        if self._server.gmail:
            caps.add("X-GM-EXT-1")
        return frozenset(caps)

    def folders(self) -> list[FolderInfo]:
        return [FolderInfo(name, f.flags) for name, f in self._server.folders.items()]

    def examine(self, folder: str) -> FolderState:
        box = self._server.folders.get(folder)
        if box is None:
            raise MailSourceError(f"메일 서버가 요청을 거절했습니다: 없는 폴더 {folder}")
        self._current = box
        return FolderState(box.validity, len(box.messages))

    def search(self, *criteria: str) -> list[int]:
        box = self._box()
        uids = sorted(box.messages)
        match criteria:
            case ("ALL",):
                return uids
            case ("UID", spec):
                start = int(spec.split(":")[0])
                found = [u for u in uids if u >= start]
                return found or uids[-1:]  # 실제 서버처럼 '*' 는 가장 큰 UID
            case ("SINCE", day):
                since = _parse_date(day)
                return [u for u in uids if box.messages[u].date.date() >= since.date()]
        raise AssertionError(f"모르는 검색 조건: {criteria}")

    def fetch(self, uids: Sequence[int], items: str) -> dict[int, dict[str, Sexp]]:
        self._server.fetch_items.append(items)
        box = self._box()
        out: dict[int, dict[str, Sexp]] = {}
        for uid in uids:
            msg = box.messages.get(uid)
            if msg is None:
                continue
            got: dict[str, Sexp] = {"UID": str(uid).encode()}
            if "RFC822.SIZE" in items:
                got["RFC822.SIZE"] = str(len(msg.data)).encode()
            if "BODYSTRUCTURE" in items:
                got["BODYSTRUCTURE"] = msg.bodystructure
            if "BODY.PEEK[HEADER]" in items:
                head, sep, _ = msg.data.partition(b"\r\n\r\n")
                got["BODY[HEADER]"] = head + sep
            if "BODY.PEEK[]" in items:
                got["BODY[]"] = msg.data
            if "X-GM-THRID" in items and self._server.gmail:
                got["X-GM-THRID"] = msg.thread.encode()
            out[uid] = got
        return out

    def close(self) -> None:
        self._server.closed += 1

    def _box(self) -> FakeFolder:
        assert self._current is not None, "examine 전에 search·fetch 를 불렀음"
        return self._current


def _parse_date(day: str) -> datetime:
    d, mon, y = day.split("-")
    return datetime(int(y), _MONTHS.index(mon) + 1, int(d), tzinfo=UTC)
