"""eml 폴더 메일 소스 — 임시 폴더의 가짜 eml 로만 (ADR 0009)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dpm.adapters.mail.eml_dir import EmlDirSource
from dpm.core.errors import MailSourceError
from dpm.domain.mail import Address, MailFolderRole
from tests.fakes.eml import b_word, eml_bytes, write_eml

NOW = datetime(2026, 12, 4, 6, 0, tzinfo=UTC)


def ago(**kw: float) -> datetime:
    return NOW - timedelta(**kw)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """실제 폴더 모양: Inbox/2026, Sent/2026, Trash/2026."""
    r = tmp_path / "MailBackup"
    write_eml(r, "Inbox/2026/a.eml", eml_bytes(message_id="<a@x>"), mtime=ago(hours=3))
    write_eml(
        r,
        "Sent/2026/b.eml",
        eml_bytes(message_id="<b@x>", sender="Me <me@us.example>", extra=b"In-Reply-To: <a@x>"),
        mtime=ago(hours=2),
    )
    write_eml(r, "Trash/2026/t.eml", eml_bytes(message_id="<t@x>"), mtime=ago(hours=1))
    write_eml(r, "Inbox/2026/c.EML", eml_bytes(message_id="<c@x>"), mtime=ago(hours=1))
    (r / "Inbox/2026/note.txt").write_text("eml 아님", encoding="utf-8")
    return r


def source(root: Path, **kw: str) -> EmlDirSource:
    return EmlDirSource("회사", root, **kw)


def test_받은·보낸_폴더만_시각_순서로_읽고_휴지통은_무시한다(root: Path) -> None:
    batch = source(root).fetch(None, now=NOW)

    assert [(m.ref, m.folder) for m in batch.mails] == [
        ("Inbox/2026/a.eml", MailFolderRole.INBOX),
        ("Sent/2026/b.eml", MailFolderRole.SENT),
        ("Inbox/2026/c.EML", MailFolderRole.INBOX),  # 확장자 대소문자 무시
    ]
    a, b, _ = batch.mails
    assert a.subject == "프로젝트 회의"
    assert a.sender == Address("kim@client.example", "Kim")
    assert a.sent_at == datetime(2026, 12, 3, 1, 0, tzinfo=UTC)
    assert a.size > 0
    assert b.in_reply_to == "a@x"
    assert not batch.more and batch.skipped == ()


def test_커서_다음부터_이어받고_새_메일이_없으면_커서는_그대로(root: Path) -> None:
    src = source(root)
    first = src.fetch(None, now=NOW)

    again = src.fetch(first.cursor, now=NOW)
    assert again.mails == () and again.cursor == first.cursor

    write_eml(root, "Inbox/2026/d.eml", eml_bytes(message_id="<d@x>"), mtime=ago(minutes=5))
    later = src.fetch(first.cursor, now=NOW)
    assert [m.message_id for m in later.mails] == ["d@x"]


def test_한도에_걸리면_more_이고_다음_묶음으로_이어진다(root: Path) -> None:
    src = source(root)

    one = src.fetch(None, now=NOW, limit=2)
    two = src.fetch(one.cursor, now=NOW, limit=2)

    assert [m.message_id for m in one.mails] == ["a@x", "b@x"] and one.more
    assert [m.message_id for m in two.mails] == ["c@x"] and not two.more


def test_막_쓰이는_파일과_그_뒤는_다음_수집으로_미룬다(root: Path) -> None:
    write_eml(root, "Inbox/2026/new.eml", eml_bytes(message_id="<new@x>"), mtime=ago(seconds=5))
    src = source(root)

    batch = src.fetch(None, now=NOW)
    assert "new@x" not in [m.message_id for m in batch.mails]

    later = src.fetch(batch.cursor, now=NOW + timedelta(minutes=1))
    assert [m.message_id for m in later.mails] == ["new@x"]


def test_첫_수집_기간보다_오래된_메일은_헤더_날짜로_거른다(root: Path) -> None:
    # 파일은 최근에 저장됐지만 메일 날짜는 40일 전
    old = eml_bytes(message_id="<old@x>", date="Sat, 24 Oct 2026 10:00:00 +0900")
    write_eml(root, "Inbox/2026/old.eml", old, mtime=ago(minutes=30))
    # 파일 시각도 오래된 것 (헤더를 읽지 않고 건너뜀)
    write_eml(root, "Inbox/2025/older.eml", eml_bytes(message_id="<o@x>"), mtime=ago(days=90))

    batch = source(root).fetch(None, now=NOW, not_before=ago(days=30))

    ids = [m.message_id for m in batch.mails]
    assert "old@x" not in ids and "o@x" not in ids
    assert ids == ["a@x", "b@x", "c@x"]


def test_읽을_수_없는_파일은_건너뛰고_계속한다(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = root / "Inbox/2026/a.eml"
    real_open = Path.open

    def fake_open(self: Path, *args: object, **kw: object):  # type: ignore[no-untyped-def]
        if self == broken:
            raise PermissionError(13, "Permission denied")
        return real_open(self, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", fake_open)

    batch = source(root).fetch(None, now=NOW)

    assert [s.ref for s in batch.skipped] == ["Inbox/2026/a.eml"]
    assert "Permission denied" in batch.skipped[0].reason
    assert [m.message_id for m in batch.mails] == ["b@x", "c@x"]
    assert batch.cursor is not None  # 건너뛴 파일도 지나간다 (매번 다시 걸리지 않게)


def test_헤더가_비어도_메일로_읽는다(root: Path) -> None:
    write_eml(root, "Inbox/2026/e.eml", b"\r\n\r\nbody only", mtime=ago(minutes=10))

    [*_, empty] = source(root).fetch(None, now=NOW).mails

    assert (empty.ref, empty.message_id, empty.subject, empty.sender) == (
        "Inbox/2026/e.eml",
        "",
        "",
        None,
    )


def test_보낸편지함_자동_찾기와_이름_지정(tmp_path: Path) -> None:
    write_eml(tmp_path, "inbox/x.eml", eml_bytes(), mtime=ago(hours=1))
    write_eml(tmp_path, "보낸편지함/y.eml", eml_bytes(message_id="<y@x>"), mtime=ago(hours=1))
    write_eml(tmp_path, "Archive/Out/z.eml", eml_bytes(message_id="<z@x>"), mtime=ago(hours=1))

    auto = source(tmp_path).fetch(None, now=NOW)
    named = source(tmp_path, sent="Archive/Out").fetch(None, now=NOW)

    assert {(m.ref, m.folder) for m in auto.mails} == {
        ("inbox/x.eml", MailFolderRole.INBOX),
        ("보낸편지함/y.eml", MailFolderRole.SENT),
    }
    assert ("Archive/Out/z.eml", MailFolderRole.SENT) in {(m.ref, m.folder) for m in named.mails}


def test_루트_폴더가_없거나_커서가_틀리면_MailSourceError(tmp_path: Path, root: Path) -> None:
    with pytest.raises(MailSourceError, match="메일 폴더가 없습니다"):
        source(tmp_path / "없음").fetch(None, now=NOW)
    with pytest.raises(MailSourceError, match="커서"):
        source(root).fetch("엉망", now=NOW)


def test_점검은_폴더별_수와_최근_수와_샘플을_본다(root: Path) -> None:
    write_eml(root, "Inbox/2025/older.eml", eml_bytes(), mtime=ago(days=90))

    probe = source(root).probe(now=NOW, recent_days=30)

    assert [(f.role, f.location, f.count) for f in probe.folders] == [
        (MailFolderRole.INBOX, "Inbox", 3),
        (MailFolderRole.SENT, "Sent", 1),
    ]
    assert (probe.total, probe.recent, probe.sample_ok) == (4, 3, True)
    assert probe.newest_at == ago(hours=1)
    assert probe.notes == ()


def test_점검_보낸편지함이_없으면_알린다(tmp_path: Path) -> None:
    write_eml(tmp_path, "Inbox/x.eml", eml_bytes(subject=b_word("x")), mtime=ago(hours=1))

    probe = source(tmp_path).probe(now=NOW, recent_days=30)

    assert probe.folders[1].location is None
    assert probe.notes == ("보낸편지함 폴더를 찾지 못함 (auto)",)
