"""IMAP 메일 소스 (ADR 0011) — Gmail 라벨 하나를 '받은 메일' 폴더로 읽는다. 읽기만 한다.

- 받은 쪽: 설정의 folders.inbox (예: Gmail 라벨 '페르소나에이아이'). 라벨 = IMAP 폴더.
- 보낸 쪽: 보낸편지함. Gmail 이면 라벨 폴더의 대화(X-GM-THRID)에 속한 메일만 — 라벨이 없는
  내 답장도 함께 모아 응답 대기를 바르게 본다. Gmail 이 아니면 보낸편지함 전체.
- 헤더·크기·BODYSTRUCTURE 만 받는다. 본문·첨부 내용은 받지 않는다 (원문은 볼 때만).
- 이어받기 커서: 폴더별 (UIDVALIDITY, 마지막 UID). UIDVALIDITY 가 바뀌면 첫 수집 기간부터 다시
  (같은 메일은 수집 쪽의 Message-ID 중복 제거로 걸러진다).
- 원문 위치(ref): '<폴더>/<UIDVALIDITY>-<UID>'. 폴더 부분은 분류의 '관련 폴더' 신호에 쓰인다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from dpm.adapters.mail import headers
from dpm.adapters.mail.body import extract_body
from dpm.adapters.mail.eml_dir import AUTO, SENT_NAMES
from dpm.adapters.mail.imap_client import ImapConnection
from dpm.adapters.mail.imap_proto import bodystructure_attachments, imap_date, number, text
from dpm.core.errors import MailSourceError
from dpm.domain.mail import FetchBatch, FolderStat, MailFolderRole, RawMail, Skipped, SourceProbe
from dpm.domain.mail_query import MailBody

log = logging.getLogger(__name__)

CHUNK = 100  # FETCH 한 번에 묻는 메일 수
# 이 기간 안 라벨 대화에 붙은 내 답장을 모은다 (스레드 묶기와 같은 창)
THREAD_WINDOW = timedelta(days=60)
GMAIL_CAPABILITY = "X-GM-EXT-1"
_HEADER_ITEMS = "(UID RFC822.SIZE BODYSTRUCTURE BODY.PEEK[HEADER])"
_CURSOR_PREFIX = "imap1:"


@dataclass(frozen=True, slots=True)
class _Cursor:
    lv: int = 0  # 라벨 폴더 UIDVALIDITY
    lu: int = 0  # 라벨 폴더 마지막 UID
    sv: int = 0  # 보낸편지함
    su: int = 0

    def encode(self) -> str:
        return f"{_CURSOR_PREFIX}{self.lv}:{self.lu}:{self.sv}:{self.su}"

    @classmethod
    def decode(cls, cursor: str | None) -> _Cursor:
        if not cursor:
            return cls()
        parts = cursor.removeprefix(_CURSOR_PREFIX).split(":")
        if (
            not cursor.startswith(_CURSOR_PREFIX)
            or len(parts) != 4
            or not all(p.isdigit() for p in parts)
        ):
            raise MailSourceError(f"이어받기 위치(커서) 형식이 올바르지 않습니다: {cursor!r}")
        lv, lu, sv, su = (int(p) for p in parts)
        return cls(lv, lu, sv, su)


@dataclass(frozen=True, slots=True)
class _Folders:
    inbox: str | None
    sent: str | None
    available: tuple[str, ...]


def make_ref(folder: str, validity: int, uid: int) -> str:
    return f"{folder}/{validity}-{uid}"


def parse_ref(ref: str) -> tuple[str, int, int]:
    folder, _, last = ref.rpartition("/")
    validity, _, uid = last.partition("-")
    if not folder or not validity.isdigit() or not uid.isdigit():
        raise MailSourceError(f"원문 위치 형식이 올바르지 않습니다: {ref}")
    return folder, int(validity), int(uid)


class ImapSource:
    def __init__(
        self,
        name: str,
        connect: Callable[[], ImapConnection],
        *,
        inbox: str = "INBOX",
        sent: str = AUTO,
        chunk: int = CHUNK,
        thread_window: timedelta = THREAD_WINDOW,
    ) -> None:
        self._name = name
        self._connect = connect
        self._inbox = inbox
        self._sent = sent
        self._chunk = chunk
        self._thread_window = thread_window

    @property
    def name(self) -> str:
        return self._name

    # ------------------------------------------------------------ 수집

    def fetch(
        self,
        cursor: str | None,
        *,
        now: datetime,
        not_before: datetime | None = None,
        limit: int = 500,
    ) -> FetchBatch:
        cur = _Cursor.decode(cursor)
        with self._session() as conn:
            gmail = GMAIL_CAPABILITY in conn.capabilities()
            folders = self._resolve(conn)
            if folders.inbox is None:
                raise MailSourceError(self._missing(folders))
            state = conn.examine(folders.inbox)
            uids = _new_uids(conn, state.validity, cur.lv, cur.lu, not_before)
            take = uids[:limit]
            mails, skipped = self._read(
                conn, folders.inbox, state.validity, take, MailFolderRole.INBOX, not_before
            )
            last = take[-1] if take else (cur.lu if cur.lv == state.validity else 0)
            cur = replace(cur, lv=state.validity, lu=last)
            if len(uids) > limit or folders.sent is None:
                return FetchBatch(
                    tuple(mails), cur.encode(), more=len(uids) > limit, skipped=tuple(skipped)
                )
            threads = self._label_threads(conn, now) if gmail else None
            sent, more_skipped, cur, more = self._fetch_sent(
                conn, folders.sent, cur, threads, not_before, limit - len(mails)
            )
        if skipped or more_skipped:
            log.warning("IMAP 메일 건너뜀", extra={"account": self._name})
        return FetchBatch(
            tuple(mails + sent), cur.encode(), more=more, skipped=tuple(skipped + more_skipped)
        )

    def _fetch_sent(
        self,
        conn: ImapConnection,
        folder: str,
        cur: _Cursor,
        threads: set[str] | None,
        not_before: datetime | None,
        room: int,
    ) -> tuple[list[RawMail], list[Skipped], _Cursor, bool]:
        state = conn.examine(folder)
        uids = _new_uids(conn, state.validity, cur.sv, cur.su, not_before)
        prev = cur.su if cur.sv == state.validity else 0
        keep = uids if threads is None else self._in_threads(conn, uids, threads)
        take = keep[: max(room, 0)]
        more = len(keep) > len(take)
        # 한도에 걸리면 받은 데까지만, 아니면 대화 밖이라 건너뛴 것까지 지나간다
        upto = take if more else uids
        last = upto[-1] if upto else prev
        mails, skipped = self._read(
            conn, folder, state.validity, take, MailFolderRole.SENT, not_before
        )
        return mails, skipped, replace(cur, sv=state.validity, su=last), more

    def _label_threads(self, conn: ImapConnection, now: datetime) -> set[str]:
        """라벨 폴더(지금 열린 폴더)의 최근 대화 ID."""
        uids = conn.search("SINCE", imap_date(now - self._thread_window))
        found: set[str] = set()
        for chunk in _chunks(uids, self._chunk):
            for item in conn.fetch(chunk, "(UID X-GM-THRID)").values():
                thread = text(item.get("X-GM-THRID"))
                if thread:
                    found.add(thread)
        return found

    def _in_threads(self, conn: ImapConnection, uids: list[int], threads: set[str]) -> list[int]:
        keep: list[int] = []
        for chunk in _chunks(uids, self._chunk):
            meta = conn.fetch(chunk, "(UID X-GM-THRID)")
            keep += [u for u in chunk if text(meta.get(u, {}).get("X-GM-THRID")) in threads]
        return keep

    def _read(
        self,
        conn: ImapConnection,
        folder: str,
        validity: int,
        uids: Sequence[int],
        role: MailFolderRole,
        not_before: datetime | None,
    ) -> tuple[list[RawMail], list[Skipped]]:
        mails: list[RawMail] = []
        skipped: list[Skipped] = []
        for chunk in _chunks(uids, self._chunk):
            meta = conn.fetch(chunk, _HEADER_ITEMS)
            for uid in chunk:
                ref = make_ref(folder, validity, uid)
                item = meta.get(uid, {})
                head = item.get("BODY[HEADER]")
                if not isinstance(head, bytes):
                    skipped.append(Skipped(ref, "메일 서버가 헤더를 주지 않음"))
                    continue
                size = number(item.get("RFC822.SIZE"))
                mail = headers.raw_mail(head, ref=ref, folder=role, size=size)
                if not_before is not None and mail.sent_at and mail.sent_at < not_before:
                    continue
                try:
                    found = bodystructure_attachments(item.get("BODYSTRUCTURE"))
                except (ValueError, IndexError, TypeError):
                    log.warning("첨부 정보를 읽지 못함", extra={"account": self._name, "ref": ref})
                    found = ()
                mails.append(replace(mail, attachments=found))
        return mails, skipped

    # ------------------------------------------------------------ 원문

    def original(self, ref: str) -> bytes:
        folder, validity, uid = parse_ref(ref)
        with self._session() as conn:
            folders = self._resolve(conn)
            if folder not in (folders.inbox, folders.sent):
                raise MailSourceError(f"수집 대상이 아닌 폴더입니다: {folder}")
            if conn.examine(folder).validity != validity:
                raise MailSourceError(
                    f"메일함이 다시 만들어져 원문 위치가 바뀌었습니다: {ref} "
                    "— 메일 프로그램에서 여세요"
                )
            item = conn.fetch([uid], "(UID BODY.PEEK[])").get(uid, {})
        data = item.get("BODY[]")
        if not isinstance(data, bytes):
            raise MailSourceError(f"원문이 메일함에 없습니다 (지워졌거나 라벨이 빠짐): {ref}")
        return data

    def body(self, ref: str) -> MailBody:
        data = self.original(ref)
        try:
            return extract_body(data)
        except Exception as exc:  # 구조가 깨진 메일 — 화면에는 알림만
            raise MailSourceError(f"본문을 읽을 수 없습니다: {ref}") from exc

    # ------------------------------------------------------------ 점검

    def probe(self, *, now: datetime, recent_days: int) -> SourceProbe:
        with self._session() as conn:
            folders = self._resolve(conn)
            stats: list[FolderStat] = []
            notes: list[str] = []
            recent, newest, sample_ok = 0, None, False
            for role, name in (
                (MailFolderRole.INBOX, folders.inbox),
                (MailFolderRole.SENT, folders.sent),
            ):
                if name is None:
                    stats.append(FolderStat(role, None, 0))
                    notes.append(f"{role.label} 폴더를 찾지 못함 ({self._wanted(role)})")
                    continue
                state = conn.examine(name)
                stats.append(FolderStat(role, name, state.exists))
                if role is not MailFolderRole.INBOX:
                    continue
                recent = len(conn.search("SINCE", imap_date(now - timedelta(days=recent_days))))
                last = conn.search("ALL")[-1:]
                sample, _ = self._read(conn, name, state.validity, last, role, None)
                if sample:
                    sample_ok, newest = True, sample[0].sent_at
            if folders.inbox is None:
                notes.append(self._missing(folders))
        return SourceProbe(
            folders=tuple(stats),
            recent=recent,
            newest_at=newest,
            sample_ok=sample_ok,
            notes=tuple(notes),
        )

    # ------------------------------------------------------------ 내부

    @contextmanager
    def _session(self) -> Iterator[ImapConnection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _wanted(self, role: MailFolderRole) -> str:
        return self._inbox if role is MailFolderRole.INBOX else self._sent

    def _resolve(self, conn: ImapConnection) -> _Folders:
        infos = [f for f in conn.folders() if "\\NOSELECT" not in f.flags]
        by_name = {f.name.casefold(): f.name for f in infos}
        inbox = by_name.get(self._inbox.casefold())
        if self._sent == AUTO:
            sent = next((f.name for f in infos if "\\SENT" in f.flags), None)
            sent = sent or next((by_name[n] for n in SENT_NAMES if n in by_name), None)
        else:
            sent = by_name.get(self._sent.casefold())
        return _Folders(inbox, sent, tuple(f.name for f in infos))

    def _missing(self, folders: _Folders) -> str:
        shown = ", ".join(folders.available[:20])
        more = " …" if len(folders.available) > 20 else ""
        return (
            f"받을 폴더(Gmail 라벨)를 찾을 수 없습니다: '{self._inbox}' — 있는 폴더: {shown}{more}"
        )


def _new_uids(
    conn: ImapConnection, validity: int, cur_v: int, cur_u: int, not_before: datetime | None
) -> list[int]:
    """이어받을 UID (오름차순). 처음이거나 UIDVALIDITY 가 바뀌었으면 첫 수집 기간부터."""
    if cur_v == validity and cur_u > 0:
        return [u for u in conn.search("UID", f"{cur_u + 1}:*") if u > cur_u]
    if not_before is not None:
        # SINCE 는 날짜 단위·서버 시각 기준 → 하루 여유를 두고, 정확한 비교는 헤더 날짜로
        return conn.search("SINCE", imap_date(not_before - timedelta(days=1)))
    return conn.search("ALL")


def _chunks(items: Sequence[int], size: int) -> Iterator[list[int]]:
    for i in range(0, len(items), size):
        yield list(items[i : i + size])
