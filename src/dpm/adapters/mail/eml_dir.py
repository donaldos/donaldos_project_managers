"""eml 폴더 메일 소스 (ADR 0009).

<루트>/<받은편지함>/**/*.eml, <루트>/<보낸편지함>/**/*.eml 을 읽기만 한다.
- 휴지통 등 그 밖의 폴더는 읽지 않는다.
- 파일 이름 규칙에 기대지 않는다 — 날짜·주소·제목은 헤더에서.
- 이어받기 커서: (파일 수정 시각 ns, 상대 경로) 순서의 마지막 위치.
- 막 쓰이는 파일(수정된 지 settle 이 안 된 것)과 그 뒤 파일은 다음 수집으로 미룬다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dpm.adapters.mail import headers
from dpm.adapters.mail.attachments import read_attachments
from dpm.adapters.mail.body import extract_body
from dpm.core.errors import MailSourceError
from dpm.domain.mail import (
    FetchBatch,
    FolderStat,
    MailFolderRole,
    RawMail,
    Skipped,
    SourceProbe,
)
from dpm.domain.mail_query import MailBody

log = logging.getLogger(__name__)

SETTLE = timedelta(seconds=30)
EML_SUFFIX = ".eml"
AUTO = "auto"
# folders.sent = "auto" 일 때 찾는 이름 (대소문자 무시)
SENT_NAMES = (
    "sent",
    "sent items",
    "sent messages",
    "sent mail",
    "보낸편지함",
    "보낸 편지함",
    "보낸메일함",
    "보낸 메일함",
)
# 파일 시각은 '저장한 때' 라 보낸 날짜보다 늦다. 첫 수집 기간 밖이 확실한 파일은 헤더도 안 읽는다.
_MTIME_MARGIN = timedelta(days=1)
_CURSOR_PREFIX = "v1:"


@dataclass(frozen=True, slots=True)
class _Entry:
    mtime_ns: int
    ref: str  # 루트 기준 상대 경로, '/' 구분
    role: MailFolderRole
    path: Path
    size: int

    @property
    def key(self) -> tuple[int, str]:
        return (self.mtime_ns, self.ref)

    @property
    def mtime(self) -> datetime:
        return datetime.fromtimestamp(self.mtime_ns / 1e9, tz=UTC)


class EmlDirSource:
    def __init__(
        self,
        name: str,
        root: Path,
        *,
        inbox: str = "INBOX",
        sent: str = AUTO,
        settle: timedelta = SETTLE,
    ) -> None:
        self._name = name
        self._root = root
        self._inbox = inbox
        self._sent = sent
        self._settle = settle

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
        after = _decode_cursor(cursor)
        settled_ns = _ns(now - self._settle)
        skip_before_ns = _ns(not_before - _MTIME_MARGIN) if not_before else None
        entries = sorted((e for e in self._entries() if e.key > after), key=lambda e: e.key)

        mails: list[RawMail] = []
        skipped: list[Skipped] = []
        last = after
        more = False
        for entry in entries:
            if entry.mtime_ns > settled_ns:
                break  # 아직 쓰는 중일 수 있음 → 이것부터 다음 수집에서
            if len(mails) >= limit:
                more = True
                break
            last = entry.key
            if skip_before_ns is not None and entry.mtime_ns < skip_before_ns:
                continue
            try:
                mail = self._read(entry)
            except (OSError, ValueError) as exc:
                reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
                skipped.append(Skipped(entry.ref, f"읽을 수 없음: {reason}"))
                continue
            when = mail.sent_at or entry.mtime
            if not_before is not None and when < not_before:
                continue
            mails.append(self._with_attachments(entry, mail))

        if skipped:
            log.warning("eml 건너뜀", extra={"account": self._name, "count": len(skipped)})
        next_cursor = _encode_cursor(last) if last != _START else cursor
        return FetchBatch(tuple(mails), next_cursor, more=more, skipped=tuple(skipped))

    # ------------------------------------------------------------ 원문

    def original(self, ref: str) -> bytes:
        path = self._resolve(ref)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise MailSourceError(f"원문을 읽을 수 없습니다: {ref} ({exc.strerror})") from exc

    def body(self, ref: str) -> MailBody:
        data = self.original(ref)
        try:
            return extract_body(data)
        except Exception as exc:  # 구조가 깨진 메일 — 화면에는 알림만
            raise MailSourceError(f"본문을 읽을 수 없습니다: {ref}") from exc

    def _resolve(self, ref: str) -> Path:
        """상대 경로 → 실제 파일. 루트 밖(.. 등)이나 eml 이 아닌 것은 거부한다."""
        root = self._root.resolve()
        path = (root / ref).resolve()
        if not path.is_relative_to(root) or path.suffix.lower() != EML_SUFFIX:
            raise MailSourceError(f"메일 폴더 밖의 경로입니다: {ref}")
        if not path.is_file():
            raise MailSourceError(f"원문 파일이 없습니다 (옮겨졌거나 지워짐): {ref}")
        return path

    # ------------------------------------------------------------ 점검

    def probe(self, *, now: datetime, recent_days: int) -> SourceProbe:
        folders = self._folders()
        entries = list(self._entries(folders))
        recent_ns = _ns(now - timedelta(days=recent_days))
        stats = tuple(
            FolderStat(
                role,
                None if path is None else path.name,
                sum(1 for e in entries if e.role is role),
            )
            for role, path in folders
        )
        notes = tuple(
            f"{role.label} 폴더를 찾지 못함 ({self._wanted(role)})"
            for role, path in folders
            if path is None
        )
        newest = max(entries, key=lambda e: e.key, default=None)
        sample_ok = False
        if newest is not None:
            try:
                self._read(newest)
                sample_ok = True
            except (OSError, ValueError):
                sample_ok = False
        return SourceProbe(
            folders=stats,
            recent=sum(1 for e in entries if e.mtime_ns >= recent_ns),
            newest_at=None if newest is None else newest.mtime,
            sample_ok=sample_ok,
            notes=notes,
        )

    # ------------------------------------------------------------ 내부

    def _folders(self) -> list[tuple[MailFolderRole, Path | None]]:
        if not self._root.is_dir():
            raise MailSourceError(f"메일 폴더가 없습니다: {self._root}")
        try:
            children = [p for p in self._root.iterdir() if p.is_dir()]
        except OSError as exc:
            raise MailSourceError(f"메일 폴더를 읽을 수 없습니다: {self._root} ({exc})") from exc
        return [(role, self._find(role, children)) for role in MailFolderRole]

    def _wanted(self, role: MailFolderRole) -> str:
        return self._inbox if role is MailFolderRole.INBOX else self._sent

    def _find(self, role: MailFolderRole, children: list[Path]) -> Path | None:
        wanted = self._wanted(role)
        names = SENT_NAMES if role is MailFolderRole.SENT and wanted == AUTO else (wanted,)
        by_name = {p.name.casefold(): p for p in children}
        for candidate in names:
            found = by_name.get(candidate.casefold())
            if found is not None:
                return found
        nested = self._root / wanted  # "Mail/Sent" 처럼 하위 경로로 적은 경우
        return nested if wanted != AUTO and nested.is_dir() else None

    def _entries(
        self, folders: list[tuple[MailFolderRole, Path | None]] | None = None
    ) -> Iterator[_Entry]:
        for role, folder in folders if folders is not None else self._folders():
            if folder is None:
                continue
            for path in folder.rglob("*"):
                if path.suffix.lower() != EML_SUFFIX:
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue  # 목록을 만든 뒤 사라진 파일
                if not path.is_file():
                    continue
                ref = path.relative_to(self._root).as_posix()
                yield _Entry(st.st_mtime_ns, ref, role, path, st.st_size)

    def _with_attachments(self, entry: _Entry, mail: RawMail) -> RawMail:
        """첨부 메타는 메일 전체를 읽어야 하므로 수집할 메일에만. 실패해도 메일은 남긴다."""
        try:
            with entry.path.open("rb") as fp:
                found = read_attachments(fp)
        except Exception:  # 본문 구조가 깨진 메일 — 헤더만으로 수집
            log.warning("첨부 정보를 읽지 못함", extra={"account": self._name, "ref": entry.ref})
            return mail
        return replace(mail, attachments=found)

    def _read(self, entry: _Entry) -> RawMail:
        with entry.path.open("rb") as fp:
            msg = headers.parse_head(headers.read_head(fp))
        senders = headers.addresses(msg, "From")
        return RawMail(
            ref=entry.ref,
            folder=entry.role,
            message_id=headers.one_id(msg, "Message-ID"),
            subject=headers.decode_words(headers.raw(msg, "Subject")),
            sender=senders[0] if senders else None,
            to=headers.addresses(msg, "To"),
            cc=headers.addresses(msg, "Cc"),
            sent_at=headers.date_utc(msg),
            in_reply_to=headers.one_id(msg, "In-Reply-To"),
            references=headers.many_ids(msg, "References"),
            size=entry.size,
        )


_START: tuple[int, str] = (-1, "")


def _ns(at: datetime) -> int:
    return int(at.timestamp() * 1_000_000_000)


def _encode_cursor(key: tuple[int, str]) -> str:
    return f"{_CURSOR_PREFIX}{key[0]}|{key[1]}"


def _decode_cursor(cursor: str | None) -> tuple[int, str]:
    if not cursor:
        return _START
    body = cursor.removeprefix(_CURSOR_PREFIX)
    stamp, sep, ref = body.partition("|")
    if body == cursor or not sep or not stamp.isdigit():
        raise MailSourceError(f"이어받기 위치(커서) 형식이 올바르지 않습니다: {cursor!r}")
    return (int(stamp), ref)
