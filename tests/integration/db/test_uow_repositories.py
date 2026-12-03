"""Unit of Work 와 리포지토리 (임시 SQLite)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.core.errors import DatabaseError
from dpm.domain.audit import AuditEntry
from dpm.domain.jobs import JobRun
from dpm.ports.uow import UnitOfWorkFactory
from tests.fakes.clock import DEFAULT_NOW

KST = timezone(timedelta(hours=9))


def test_포트_타입으로_쓸_수_있다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    factory: UnitOfWorkFactory = uow_factory
    with factory() as uow:
        assert uow.meta.get("x") is None


# ---------------------------------------------------------------- 트랜잭션


def test_commit하면_다음_UoW에서_보인다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with uow_factory() as uow:
        uow.meta.set("schema_note", "처음")
        uow.commit()

    with uow_factory() as uow:
        assert uow.meta.get("schema_note") == "처음"


def test_commit하지_않으면_되돌린다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with uow_factory() as uow:
        uow.meta.set("k", "v")

    with uow_factory() as uow:
        assert uow.meta.get("k") is None


def test_예외가_나면_되돌리고_예외는_그대로_올라간다(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
) -> None:
    with pytest.raises(KeyError), uow_factory() as uow:
        uow.meta.set("k", "v")
        raise KeyError("업무 오류")

    with uow_factory() as uow:
        assert uow.meta.get("k") is None


def test_rollback_이후_commit해도_되돌린_내용은_없다(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
) -> None:
    with uow_factory() as uow:
        uow.meta.set("a", "1")
        uow.rollback()
        uow.meta.set("b", "2")
        uow.commit()

    with uow_factory() as uow:
        assert (uow.meta.get("a"), uow.meta.get("b")) == (None, "2")


def test_SQLAlchemy_예외는_DatabaseError로_감싼다(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
) -> None:
    run = JobRun(job=None, started_at=DEFAULT_NOW)  # type: ignore[arg-type]  # NOT NULL 위반 유도
    with pytest.raises(DatabaseError) as info, uow_factory() as uow:
        uow.job_runs.add(run)

    assert isinstance(info.value.__cause__, IntegrityError)


def test_UoW는_with_밖에서_쓸_수_없다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    uow = uow_factory()

    with pytest.raises(RuntimeError, match="열려 있지 않습니다"):
        uow.commit()


# ---------------------------------------------------------------- app_meta


def test_app_meta_같은_키는_덮어쓴다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with uow_factory() as uow:
        uow.meta.set("last_backup", "a")
        uow.commit()
    with uow_factory() as uow:
        uow.meta.set("last_backup", "b")
        uow.commit()

    with uow_factory() as uow:
        assert uow.meta.get("last_backup") == "b"


# ---------------------------------------------------------------- job_runs


def test_job_run_추가_종료_조회(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with uow_factory() as uow:
        run = uow.job_runs.add(JobRun(job="mail_ingest", started_at=DEFAULT_NOW))
        uow.commit()
    assert run.id is not None

    done = run.finish(at=DEFAULT_NOW + timedelta(seconds=5), ok=False, error="접속 실패")
    with uow_factory() as uow:
        uow.job_runs.update(done)
        uow.commit()

    with uow_factory() as uow:
        assert uow.job_runs.get(run.id) == done


def test_시각은_UTC_aware로_돌아온다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    kst = datetime(2026, 12, 3, 18, 0, tzinfo=KST)
    with uow_factory() as uow:
        run = uow.job_runs.add(JobRun(job="j", started_at=kst))
        uow.commit()

    with uow_factory() as uow:
        loaded = uow.job_runs.get(run.id or 0)

    assert loaded is not None
    assert loaded.started_at == kst
    assert loaded.started_at.tzinfo == UTC
    assert loaded.started_at.hour == 9


def test_시간대_없는_시각은_거부한다(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with pytest.raises(DatabaseError), uow_factory() as uow:
        uow.job_runs.add(JobRun(job="j", started_at=datetime(2026, 12, 3)))


def test_없는_job_run_update는_LookupError(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    with pytest.raises(LookupError), uow_factory() as uow:
        uow.job_runs.update(JobRun(job="j", started_at=DEFAULT_NOW, id=999))


def test_recent는_최근_순_작업별_필터_개수_제한(
    uow_factory: SqlAlchemyUnitOfWorkFactory,
) -> None:
    with uow_factory() as uow:
        for i, job in enumerate(["a", "b", "a", "a"]):
            uow.job_runs.add(JobRun(job=job, started_at=DEFAULT_NOW + timedelta(minutes=i)))
        uow.commit()

    with uow_factory() as uow:
        all_runs = uow.job_runs.recent()
        only_a = uow.job_runs.recent(job="a", limit=2)

    assert [r.job for r in all_runs] == ["a", "a", "b", "a"]
    assert [r.started_at.minute for r in only_a] == [3, 2]


# ---------------------------------------------------------------- audit_log


def test_audit_log_추가와_엔티티별_조회(uow_factory: SqlAlchemyUnitOfWorkFactory) -> None:
    first = AuditEntry(
        entity="project",
        entity_id="p-1",
        action="update",
        at=DEFAULT_NOW,
        diff={"status": ["진행", "종료"], "tags": ["a", "b"]},
    )
    second = AuditEntry(
        entity="project", entity_id="p-1", action="archive", at=DEFAULT_NOW + timedelta(1)
    )
    other = AuditEntry(entity="project", entity_id="p-2", action="create", at=DEFAULT_NOW)
    with uow_factory() as uow:
        saved = uow.audit.add(first)
        uow.audit.add(second)
        uow.audit.add(other)
        uow.commit()

    with uow_factory() as uow:
        entries = uow.audit.list_for("project", "p-1")

    assert saved.id is not None
    assert [e.action for e in entries] == ["update", "archive"]
    assert entries[0].diff == {"status": ["진행", "종료"], "tags": ["a", "b"]}
    assert entries[1].diff == {}


def test_audit_diff의_한글은_그대로_저장된다(
    uow_factory: SqlAlchemyUnitOfWorkFactory, engine: Engine
) -> None:
    with uow_factory() as uow:
        uow.audit.add(
            AuditEntry(entity="e", entity_id="1", action="a", at=DEFAULT_NOW, diff={"n": "홍길동"})
        )
        uow.commit()

    with engine.connect() as conn:
        raw = conn.execute(text("SELECT diff FROM audit_log")).scalar_one()

    assert "홍길동" in raw
