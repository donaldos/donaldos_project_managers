"""마이그레이션 테스트 — 업그레이드·다운그레이드, 모델과 스크립트 일치, 마이그레이션 전 스냅샷."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from dpm.adapters.db.migrations import (
    SNAPSHOT_PREFIX,
    alembic_config,
    current_revision,
    head_revision,
    prune_snapshots,
    upgrade_to_head,
)
from dpm.adapters.db.models import Base
from dpm.core.clock import file_stamp
from dpm.core.errors import MigrationError
from dpm.domain.suggestions import SuggestionKind, suggestion_key
from tests.fakes.clock import DEFAULT_STAMP, FixedClock

APP_TABLES = {
    "app_meta",
    "job_runs",
    "audit_log",
    "organizations",
    "organization_domains",
    "projects",
    "contacts",
    "contact_emails",
    "project_members",
    "project_traits",
    "mail_accounts",
    "mail_threads",
    "mails",
    "thread_classifications",
    "mail_classifications",
    "thread_assignments",
    "mail_handling",
    "mail_digests",
    "ai_usage",
    "todos",
    "suggestions",
}
# 0008 이후에 생긴 테이블 (0007 로 내리면 사라짐)
CLASSIFICATION_TABLES = {
    "thread_classifications",
    "mail_classifications",
    "thread_assignments",
    "mail_handling",
    "mail_digests",
    "ai_usage",
    "todos",
    "suggestions",
}


def tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def alembic(engine: Engine, action: str, revision: str) -> None:
    with engine.begin() as conn:
        getattr(command, action)(alembic_config(conn), revision)


# ---------------------------------------------------------------- 스키마


def test_빈_DB를_head까지_올리고_스냅샷은_만들지_않는다(
    raw_engine: Engine, snapshot_dir: Path, clock: FixedClock
) -> None:
    report = upgrade_to_head(raw_engine, snapshot_dir=snapshot_dir, now=clock.now())

    assert report.from_revision is None
    assert report.to_revision == head_revision()
    assert report.changed is True
    assert report.snapshot is None
    assert not snapshot_dir.exists()
    assert tables(raw_engine) == APP_TABLES | {"alembic_version"}
    assert current_revision(raw_engine) == head_revision()


def test_이미_최신이면_아무것도_하지_않는다(
    engine: Engine, snapshot_dir: Path, clock: FixedClock
) -> None:
    report = upgrade_to_head(engine, snapshot_dir=snapshot_dir, now=clock.now())

    assert report.changed is False
    assert report.snapshot is None
    assert not snapshot_dir.exists()


def test_모든_리비전은_올리고_내리고_다시_올릴_수_있다(raw_engine: Engine) -> None:
    """stairway: 리비전마다 upgrade → downgrade → upgrade."""
    script = ScriptDirectory.from_config(alembic_config())
    revisions = list(reversed(list(script.walk_revisions())))
    assert revisions, "마이그레이션이 하나도 없음"

    for rev in revisions:
        down = rev.down_revision or "base"
        assert isinstance(down, str), "병합 리비전은 아직 없다고 가정"
        alembic(raw_engine, "upgrade", rev.revision)
        alembic(raw_engine, "downgrade", down)
        alembic(raw_engine, "upgrade", rev.revision)
        assert current_revision(raw_engine) == rev.revision


def test_base까지_내리면_앱_테이블이_모두_사라진다(engine: Engine) -> None:
    alembic(engine, "downgrade", "base")

    assert tables(engine) & APP_TABLES == set()
    assert current_revision(engine) is None


def test_모델과_마이그레이션_스크립트가_일치한다(engine: Engine) -> None:
    """모델을 바꾸고 마이그레이션을 빠뜨리면 실패한다."""
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)

    assert diff == []


def test_0001에서_0002로_올려도_기존_이력이_남고_내리면_새_테이블만_사라진다(
    raw_engine: Engine,
) -> None:
    alembic(raw_engine, "upgrade", "0001")
    with raw_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO audit_log (entity, entity_id, action, diff, at) "
                "VALUES ('x', '1', 'created', '{}', '2026-12-01 00:00:00')"
            )
        )

    alembic(raw_engine, "upgrade", "0002")
    with raw_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar() == 1
    indexes = {i["name"] for i in inspect(raw_engine).get_indexes("audit_log")}
    assert "ix_audit_log_at" in indexes

    alembic(raw_engine, "downgrade", "0001")
    assert tables(raw_engine) == {"app_meta", "job_runs", "audit_log", "alembic_version"}
    with raw_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar() == 1


def test_0002_제약조건이_잘못된_값을_막는다(engine: Engine) -> None:
    """CHECK·UNIQUE(NOCASE)·FK 는 서비스 검증을 우회한 쓰기도 막는다."""
    now = "'2026-12-01 00:00:00'"
    org = f"INSERT INTO organizations VALUES ('o1', 'ACME', 'customer', '', NULL, {now}, {now})"
    project = (
        "INSERT INTO projects (id, code, name, org_id, type, status, priority, description, "
        "sort_order, created_at, updated_at) VALUES "
        "('{id}', '{code}', 'n', {org}, '', '{status}', 'medium', '', 0, " + now + ", " + now + ")"
    )
    with engine.begin() as conn:
        conn.execute(text(org))
        conn.execute(text(project.format(id="p1", code="P-1", org="'o1'", status="active")))

    bad = [
        org.replace("'o1', 'ACME'", "'o2', 'acme'"),  # 이름 대소문자만 다름
        org.replace("'o1', 'ACME', 'customer'", "'o3', 'X', 'vendor'"),  # 구분 값
        project.format(id="p2", code="p-1", org="NULL", status="active"),  # 코드 대소문자
        project.format(id="p3", code="P-3", org="NULL", status="done"),  # 상태 값
        project.format(id="p4", code="P-4", org="'nope'", status="active"),  # 없는 조직
        "DELETE FROM organizations WHERE id = 'o1'",  # 프로젝트가 쓰는 조직
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))


def test_0005_특성_제약조건과_프로젝트_삭제시_함께_삭제(engine: Engine) -> None:
    now = "'2026-12-04 00:00:00'"
    trait = (
        "INSERT INTO project_traits (project_id, kind, value, added_at) "
        "VALUES ('{p}', '{k}', '{v}', {now})"
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, code, name, type, status, priority, description, "
                f"sort_order, created_at, updated_at) VALUES ('p1', 'P', 'n', '', 'active', "
                f"'medium', '', 0, {now}, {now})"
            )
        )
        conn.execute(text(trait.format(p="p1", k="keyword", v="AICC", now=now)))

    bad = [
        trait.format(p="p1", k="keyword", v="aicc", now=now),  # 대소문자만 다름
        trait.format(p="p1", k="weight", v="x", now=now),  # 종류 값
        trait.format(p="nope", k="keyword", v="x", now=now),  # 없는 프로젝트
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))

    with engine.begin() as conn:
        conn.execute(text(trait.format(p="p1", k="exclude", v="AICC", now=now)))  # 종류가 다르면 OK
        conn.execute(text("DELETE FROM projects WHERE id = 'p1'"))
        assert conn.execute(text("SELECT count(*) FROM project_traits")).scalar() == 0


def test_0006_기존_프로젝트는_빈_Notion_링크로_남고_내리면_열만_사라진다(
    raw_engine: Engine,
) -> None:
    alembic(raw_engine, "upgrade", "0005")
    now = "'2026-12-04 00:00:00'"
    with raw_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, code, name, type, status, priority, description, "
                f"sort_order, created_at, updated_at) VALUES ('p1', 'P', 'n', '', 'active', "
                f"'medium', '', 0, {now}, {now})"
            )
        )

    alembic(raw_engine, "upgrade", "0006")
    with raw_engine.connect() as conn:
        assert conn.execute(text("SELECT notion_url FROM projects")).scalar() == ""

    alembic(raw_engine, "downgrade", "0005")
    columns = {c["name"] for c in inspect(raw_engine).get_columns("projects")}
    assert "notion_url" not in columns
    with raw_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM projects")).scalar() == 1


def test_0007_메일_제약조건과_내리면_메일_테이블만_사라진다(engine: Engine) -> None:
    now = "'2026-12-04 00:00:00'"
    thread = f"INSERT INTO mail_threads VALUES ('t1', 'k', {now}, {now}, 1)"
    mail = (
        "INSERT INTO mails (id, account, source_ref, folder, direction, message_id, thread_id, "
        'subject, from_email, from_name, to_addrs, cc_addrs, in_reply_to, "references", size, '
        "attachments, fetched_at) VALUES ('{id}', 'a', 'r', '{folder}', '{dir}', '{mid}', "
        "'{thread}', '', '', '', '[]', '[]', '', '[]', 0, '[]', " + now + ")"
    )
    ok = {"folder": "inbox", "dir": "in", "thread": "t1"}
    with engine.begin() as conn:
        conn.execute(text(thread))
        conn.execute(text(mail.format(id="m1", mid="x@y", **ok)))

    bad = [
        mail.format(id="m2", mid="x@y", **ok),  # 같은 Message-ID
        mail.format(id="m3", mid="z", **(ok | {"folder": "trash"})),  # 폴더 값
        mail.format(id="m4", mid="w", **(ok | {"dir": "both"})),  # 방향 값
        mail.format(id="m5", mid="v", **(ok | {"thread": "none"})),  # 없는 스레드
        "DELETE FROM mail_threads WHERE id = 't1'",  # 메일이 쓰는 스레드
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))

    alembic(engine, "downgrade", "0006")
    mail_tables = {"mail_accounts", "mail_threads", "mails"} | CLASSIFICATION_TABLES
    assert tables(engine) == APP_TABLES - mail_tables | {"alembic_version"}


def test_0008_분류_결과는_메일·스레드와_함께_지워지고_프로젝트를_지우면_비워진다(
    engine: Engine,
) -> None:
    now = "'2026-12-04 00:00:00'"
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO mail_threads VALUES ('t1', 'k', {now}, {now}, 1)"))
        conn.execute(
            text(
                "INSERT INTO projects (id, code, name, type, status, priority, description, "
                "notion_url, sort_order, created_at, updated_at) VALUES "
                f"('p1', 'P1', 'P', '', 'active', 'medium', '', '', 1, {now}, {now})"
            )
        )
        conn.execute(
            text(
                "INSERT INTO thread_classifications VALUES "
                f"('t1', 'work', 'p1', 'rule', 'h', 1, {now})"
            )
        )
    bad = [
        f"INSERT INTO thread_classifications VALUES ('t1x', 'work', NULL, 'rule', 'h', 1, {now})",
        "UPDATE thread_classifications SET category = 'spam' WHERE thread_id = 't1'",
        "UPDATE thread_classifications SET verdict = 'maybe' WHERE thread_id = 't1'",
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM projects WHERE id = 'p1'"))
        assert conn.execute(text("SELECT project_id FROM thread_classifications")).all() == [
            (None,)
        ]
        conn.execute(text("DELETE FROM mail_threads WHERE id = 't1'"))
        assert conn.execute(text("SELECT count(*) FROM thread_classifications")).scalar() == 0

    alembic(engine, "downgrade", "0007")
    assert tables(engine) == APP_TABLES - CLASSIFICATION_TABLES | {"alembic_version"}


def test_0009_수동_지정은_프로젝트나_스레드를_지우면_함께_지워진다(engine: Engine) -> None:
    now = "'2026-12-04 00:00:00'"
    with engine.begin() as conn:
        for tid in ("t1", "t2"):
            conn.execute(text(f"INSERT INTO mail_threads VALUES ('{tid}', 'k', {now}, {now}, 1)"))
        conn.execute(
            text(
                "INSERT INTO projects (id, code, name, type, status, priority, description, "
                "notion_url, sort_order, created_at, updated_at) VALUES "
                f"('p1', 'P1', 'P', '', 'active', 'medium', '', '', 1, {now}, {now})"
            )
        )
        conn.execute(text(f"INSERT INTO thread_assignments VALUES ('t1', 'p1', {now})"))
        conn.execute(
            text(f"INSERT INTO thread_assignments VALUES ('t2', NULL, {now})")
        )  # 업무 아님

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text(f"INSERT INTO thread_assignments VALUES ('t3', NULL, {now})"))

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM projects WHERE id = 'p1'"))
        conn.execute(text("DELETE FROM mail_threads WHERE id = 't2'"))
        assert conn.execute(text("SELECT count(*) FROM thread_assignments")).scalar() == 0

    alembic(engine, "downgrade", "0008")
    assert "thread_assignments" not in tables(engine)


def test_0010_처리_기록은_상태를_검사하고_스레드를_지우면_함께_지워진다(engine: Engine) -> None:
    alembic(engine, "downgrade", "0010")
    now = "'2026-12-09 00:00:00'"
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO mail_threads VALUES ('t1', 'k', {now}, {now}, 1)"))
        conn.execute(
            text(f"INSERT INTO thread_handling VALUES ('t1', 'done', 'portal_reply', '', {now})")
        )

    for bad in ("('t1', 'finished', NULL, '', ", "('t1', 'done', 'fax', '', "):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text("DELETE FROM thread_handling"))
            conn.execute(text(f"INSERT INTO thread_handling VALUES {bad}{now})"))

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM mail_threads WHERE id = 't1'"))
        assert conn.execute(text("SELECT count(*) FROM thread_handling")).scalar() == 0

    alembic(engine, "downgrade", "0009")
    assert "thread_handling" not in tables(engine)


def insert_mail(conn: Connection, mid: str, thread: str, direction: str, at: str) -> None:
    conn.execute(
        text(
            "INSERT INTO mails (id, account, source_ref, folder, direction, message_id, "
            "thread_id, subject, from_email, from_name, to_addrs, cc_addrs, sent_at, "
            'in_reply_to, "references", size, attachments, fetched_at) VALUES '
            f"('{mid}', 'a', 'r/{mid}', 'inbox', '{direction}', '<{mid}>', '{thread}', '', "
            f"'', '', '[]', '[]', {at}, '', '[]', 0, '[]', {at})"
        )
    )


def test_0011_스레드_기록은_마지막_받은_메일로_옮기고_되돌릴_수_있다(engine: Engine) -> None:
    alembic(engine, "downgrade", "0010")
    t1, t2, t3 = "'2026-12-09 01:00:00'", "'2026-12-09 02:00:00'", "'2026-12-09 03:00:00'"
    with engine.begin() as conn:
        for tid in ("t1", "t2"):
            conn.execute(text(f"INSERT INTO mail_threads VALUES ('{tid}', 'k', {t1}, {t3}, 1)"))
        insert_mail(conn, "a1", "t1", "in", t1)
        insert_mail(conn, "a2", "t1", "in", t2)  # 마지막 받은 메일
        insert_mail(conn, "a3", "t1", "out", t3)
        insert_mail(conn, "b1", "t2", "out", t1)  # 받은 메일 없음 → 옮기지 않음
        conn.execute(
            text(f"INSERT INTO thread_handling VALUES ('t1', 'done', 'portal_reply', '메모', {t3})")
        )
        conn.execute(
            text(f"INSERT INTO thread_handling VALUES ('t2', 'reviewing', NULL, '', {t3})")
        )
        conn.execute(
            text(
                "INSERT INTO audit_log (entity, entity_id, action, diff, at) "
                f"VALUES ('mail_handling', 't1', 'created', '{{}}', {t3})"
            )
        )

    alembic(engine, "upgrade", "0011")
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT mail_id, status, method, note FROM mail_handling")).all()
        assert rows == [("a2", "done", "portal_reply", "메모")]
        entities = conn.execute(text("SELECT entity FROM audit_log")).scalars().all()
        assert entities == ["mail_thread_handling"]  # 옛 스레드 이력은 이름을 바꿔 둔다
        conn.execute(text("DELETE FROM mails WHERE id = 'a2'"))
        assert conn.execute(text("SELECT count(*) FROM mail_handling")).scalar() == 0
        conn.execute(text(f"INSERT INTO mail_handling VALUES ('a1', 'reviewing', NULL, '', {t3})"))

    alembic(engine, "downgrade", "0010")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT thread_id, status FROM thread_handling")).all() == [
            ("t1", "reviewing")
        ]
        assert conn.execute(text("SELECT entity FROM audit_log")).scalars().all() == [
            "mail_handling"
        ]
    assert "mail_handling" not in tables(engine)


def test_0012_메일_정리는_메일을_지우면_함께_지워지고_되돌릴_수_있다(engine: Engine) -> None:
    now = "'2026-12-09 01:00:00'"
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO mail_threads VALUES ('t1', 'k', {now}, {now}, 1)"))
        insert_mail(conn, "a1", "t1", "in", now)
        conn.execute(
            text(
                "INSERT INTO mail_digests VALUES "
                f"('a1', '{{\"headline\": \"h\"}}', 'claude-sonnet-5-5', '1', 'hash', 1, {now})"
            )
        )
        conn.execute(
            text(
                "INSERT INTO ai_usage (at, feature, model, input_tokens, output_tokens, cost_usd) "
                f"VALUES ({now}, 'mail_digest', 'claude-sonnet-5-5', 10, 5, 0.001)"
            )
        )
        conn.execute(text("DELETE FROM mails WHERE id = 'a1'"))
        assert conn.execute(text("SELECT count(*) FROM mail_digests")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM ai_usage")).scalar() == 1  # 비용 기록은 남김

    alembic(engine, "downgrade", "0011")
    assert {"mail_digests", "ai_usage"} & tables(engine) == set()


def test_0013_저장된_정리의_할_일_후보를_제안으로_채운다(engine: Engine) -> None:
    alembic(engine, "downgrade", "0012")
    now = "'2026-12-09 01:00:00'"
    data = (
        '{"headline": "h", "todos": [{"owner": "me", "text": "견적  회신", "due": "2026-12-12"},'
        ' {"owner": "other", "text": "견적 회신", "due": ""}, {"owner": "me", "text": " "}]}'
    )
    with engine.begin() as conn:
        conn.execute(text(f"INSERT INTO mail_threads VALUES ('t1', 'k', {now}, {now}, 1)"))
        insert_mail(conn, "a1", "t1", "in", now)
        conn.execute(
            text(f"INSERT INTO mail_digests VALUES ('a1', :d, 'm', '1', 'h', 1, {now})"),
            {"d": data},
        )

    alembic(engine, "upgrade", "0013")
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT kind, mail_id, key, payload, status FROM suggestions"))
        [(kind, mail_id, key, payload, status)] = rows.all()  # 같은 글(공백 차이)·빈 글은 하나로
    assert (kind, mail_id, status) == ("todo", "a1", "pending")
    assert key == suggestion_key(SuggestionKind.TODO, "a1", "견적 회신")  # 도메인과 같은 열쇠
    assert json.loads(payload) == {"text": "견적  회신", "owner": "me", "due": "2026-12-12"}

    bad = [
        "UPDATE suggestions SET status = 'maybe'",
        f"INSERT INTO todos (id, title, owner, status, priority, source, note, created_at, "
        f"updated_at) VALUES ('x', 't', 'boss', 'open', 'medium', 'manual', '', {now}, {now})",
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql))
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO todos (id, title, owner, status, priority, source, mail_id, note, "
                f"created_at, updated_at) VALUES ('d1', 't', 'me', 'open', 'medium', 'mail', 'a1', "
                f"'', {now}, {now})"
            )
        )
        conn.execute(text("DELETE FROM mails WHERE id = 'a1'"))
        assert conn.execute(text("SELECT count(*) FROM suggestions")).scalar() == 0
        assert conn.execute(text("SELECT mail_id FROM todos")).all() == [(None,)]  # 할 일은 남김

    alembic(engine, "downgrade", "0012")
    assert {"todos", "suggestions"} & tables(engine) == set()


# ---------------------------------------------------------------- 스냅샷


@pytest.fixture
def old_db_with_data(engine: Engine) -> Engine:
    """적용할 마이그레이션이 남은 '이전 버전' DB 를 흉내 낸다: base 로 내리고 데이터를 남긴다."""
    alembic(engine, "downgrade", "base")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE legacy_note (v TEXT)"))
        conn.execute(text("INSERT INTO legacy_note VALUES ('지켜야 할 데이터')"))
    return engine


def test_마이그레이션_전에_스냅샷을_만든다(
    old_db_with_data: Engine, snapshot_dir: Path, clock: FixedClock
) -> None:
    snap = upgrade_to_head(old_db_with_data, snapshot_dir=snapshot_dir, now=clock.now()).snapshot

    assert isinstance(snap, Path)
    assert snap.parent == snapshot_dir
    assert snap.name == f"{SNAPSHOT_PREFIX}{DEFAULT_STAMP}-base.db"
    with sqlite3.connect(snap) as conn:
        assert conn.execute("SELECT v FROM legacy_note").fetchall() == [("지켜야 할 데이터",)]
        snap_tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert snap_tables & APP_TABLES == set()  # 마이그레이션 전 상태
    assert current_revision(old_db_with_data) == head_revision()


def test_스냅샷이_실패하면_마이그레이션하지_않는다(
    old_db_with_data: Engine, tmp_path: Path, clock: FixedClock
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("파일이라 폴더를 만들 수 없음")

    with pytest.raises(MigrationError, match="스냅샷 실패"):
        upgrade_to_head(old_db_with_data, snapshot_dir=blocker / "sub", now=clock.now())

    assert current_revision(old_db_with_data) is None
    assert tables(old_db_with_data) & APP_TABLES == set()


def test_오래된_스냅샷은_정해진_개수만_남긴다(
    old_db_with_data: Engine, snapshot_dir: Path, clock: FixedClock
) -> None:
    snapshot_dir.mkdir(parents=True)
    for day in range(1, 4):
        (snapshot_dir / f"{SNAPSHOT_PREFIX}202611{day:02d}-000000-base.db").write_bytes(b"")
    unrelated = snapshot_dir / "keep-me.txt"
    unrelated.write_text("x")

    snap = upgrade_to_head(
        old_db_with_data, snapshot_dir=snapshot_dir, now=clock.now(), keep=2
    ).snapshot

    remaining = sorted(p.name for p in snapshot_dir.glob(f"{SNAPSHOT_PREFIX}*.db"))
    assert snap is not None
    assert remaining == [f"{SNAPSHOT_PREFIX}20261103-000000-base.db", snap.name]
    assert unrelated.exists()


def test_prune_keep_0이면_모두_지운다(tmp_path: Path) -> None:
    for i in range(3):
        (tmp_path / f"{SNAPSHOT_PREFIX}{i}.db").write_bytes(b"")

    removed = prune_snapshots(tmp_path, keep=0)

    assert len(removed) == 3
    assert list(tmp_path.iterdir()) == []


def test_스냅샷_이름에_가짜_시계_시각이_들어간다(
    old_db_with_data: Engine, snapshot_dir: Path, clock: FixedClock
) -> None:
    later = clock.advance(hours=5, minutes=7)

    snap = upgrade_to_head(old_db_with_data, snapshot_dir=snapshot_dir, now=later).snapshot

    assert snap is not None
    assert file_stamp(later) in snap.name
