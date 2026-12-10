"""SQLAlchemy 모델. 이 패키지(adapters/db) 밖으로 내보내지 않는다.

스키마를 바꾸면 반드시 Alembic 마이그레이션을 추가한다
(`uv run alembic revision --autogenerate -m "설명"`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from dpm.adapters.db.types import UTCDateTime
from dpm.domain.classification import MailCategory, Verdict
from dpm.domain.mail import MailFolderRole
from dpm.domain.mail_handling import HandlingStatus, ResolutionMethod
from dpm.domain.mail_store import MailDirection
from dpm.domain.members import ProjectRole
from dpm.domain.organizations import OrgKind
from dpm.domain.projects import Priority, ProjectStatus
from dpm.domain.suggestions import SuggestionKind, SuggestionStatus
from dpm.domain.todos import TodoOwner, TodoSource, TodoStatus
from dpm.domain.traits import TraitKind

# 제약 조건 이름을 고정해야 SQLite batch 마이그레이션에서 다시 찾을 수 있다
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

ID_LEN = 36  # UUID 문자열


def _one_of(column: str, values: list[str]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class AppMetaRow(Base):
    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class JobRunRow(Base):
    __tablename__ = "job_runs"
    __table_args__ = (Index(None, "job", "started_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    ok: Mapped[bool | None]
    summary: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


class AuditLogRow(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "entity", "entity_id"), Index(None, "at"))

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(50))
    diff: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(UTCDateTime())


class OrganizationRow(Base):
    __tablename__ = "organizations"
    __table_args__ = (CheckConstraint(_one_of("kind", [k.value for k in OrgKind]), name="kind"),)

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    name: Mapped[str] = mapped_column(String(200, collation="NOCASE"), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text, default="")
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())

    domains: Mapped[list[OrganizationDomainRow]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
        order_by="OrganizationDomainRow.position",
    )


class OrganizationDomainRow(Base):
    """도메인 하나는 조직 하나에만 속한다 (자동 연결이 한 곳으로 정해지도록)."""

    __tablename__ = "organization_domains"

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(default=0)  # 입력한 순서 유지


class ContactRow(Base):
    __tablename__ = "contacts"

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    name: Mapped[str] = mapped_column(String(100, collation="NOCASE"), index=True)
    org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(100), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())

    emails: Mapped[list[ContactEmailRow]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
        order_by="ContactEmailRow.position",
    )


class ContactEmailRow(Base):
    """주소 하나는 담당자 한 명에게만 속한다 (메일 주소 → 담당자 자동 연결)."""

    __tablename__ = "contact_emails"

    email: Mapped[str] = mapped_column(String(254), primary_key=True)  # 소문자
    contact_id: Mapped[str] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(default=0)  # 첫 번째 = 대표 주소


class ProjectMemberRow(Base):
    """프로젝트·담당자 한 쌍 = 역할 하나.

    프로젝트를 지우면 함께 지워지고, 멤버인 담당자는 지울 수 없다.
    """

    __tablename__ = "project_members"
    __table_args__ = (
        CheckConstraint(_one_of("role", [r.value for r in ProjectRole]), name="role"),
    )

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    contact_id: Mapped[str] = mapped_column(
        ForeignKey("contacts.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    added_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ProjectTraitRow(Base):
    """프로젝트 특성 한 줄 (종류 + 값). 같은 프로젝트·종류에서 값은 대소문자 무시로 하나."""

    __tablename__ = "project_traits"
    __table_args__ = (
        CheckConstraint(_one_of("kind", [k.value for k in TraitKind]), name="kind"),
        UniqueConstraint("project_id", "kind", "value"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    value: Mapped[str] = mapped_column(String(200, collation="NOCASE"))
    added_at: Mapped[datetime] = mapped_column(UTCDateTime())


class MailAccountRow(Base):
    """계정별 수집 상태. 계정 정의는 설정 파일에 있고 여기는 '어디까지 읽었나' 만."""

    __tablename__ = "mail_accounts"

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    cursor: Mapped[str | None] = mapped_column(Text)
    first_fetch_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_fetch_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class MailThreadRow(Base):
    __tablename__ = "mail_threads"
    __table_args__ = (Index(None, "subject_key", "last_at"),)

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    subject_key: Mapped[str] = mapped_column(Text)
    first_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    mail_count: Mapped[int] = mapped_column(default=1)


class MailRow(Base):
    """메일 한 통 = 헤더·첨부 메타·원문 위치. 본문은 저장하지 않는다 (데이터 원칙 3).

    to/cc 는 [[email, name], ...], attachments 는 [{filename, content_type, size, inline}].
    """

    __tablename__ = "mails"
    __table_args__ = (
        CheckConstraint(_one_of("folder", [f.value for f in MailFolderRole]), name="folder"),
        CheckConstraint(_one_of("direction", [d.value for d in MailDirection]), name="direction"),
        Index(None, "sent_at"),
    )

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    account: Mapped[str] = mapped_column(String(100), index=True)
    source_ref: Mapped[str] = mapped_column(Text)
    folder: Mapped[str] = mapped_column(String(10))
    direction: Mapped[str] = mapped_column(String(3))
    message_id: Mapped[str] = mapped_column(String(500), unique=True)
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("mail_threads.id", ondelete="RESTRICT"), index=True
    )
    subject: Mapped[str] = mapped_column(Text, default="")
    from_email: Mapped[str] = mapped_column(String(254), default="", index=True)
    from_name: Mapped[str] = mapped_column(String(200), default="")
    to_addrs: Mapped[list[list[str]]] = mapped_column(JSON, default=list)
    cc_addrs: Mapped[list[list[str]]] = mapped_column(JSON, default=list)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    in_reply_to: Mapped[str] = mapped_column(String(500), default="", index=True)
    references: Mapped[list[str]] = mapped_column(JSON, default=list)
    size: Mapped[int] = mapped_column(default=0)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime())
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class ThreadClassificationRow(Base):
    """스레드 분류 결과 (ADR 0010). rules_hash·mail_count 가 지금과 다르면 다시 분류한다."""

    __tablename__ = "thread_classifications"
    __table_args__ = (
        CheckConstraint(_one_of("category", [c.value for c in MailCategory]), name="category"),
        CheckConstraint(_one_of("verdict", [v.value for v in Verdict]), name="verdict"),
    )

    thread_id: Mapped[str] = mapped_column(
        ForeignKey("mail_threads.id", ondelete="CASCADE"), primary_key=True
    )
    category: Mapped[str] = mapped_column(String(10))
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    verdict: Mapped[str] = mapped_column(String(10))
    rules_hash: Mapped[str] = mapped_column(String(16))
    mail_count: Mapped[int] = mapped_column()
    classified_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ThreadAssignmentRow(Base):
    """사람의 지정 (2-7). 분류 결과와 따로 두어 '전부 다시 분류' 가 지우지 않는다.

    project_id 가 NULL 이면 '업무 아님'. 프로젝트를 지우면 지정도 사라진다 (규칙으로 돌아감).
    """

    __tablename__ = "thread_assignments"

    thread_id: Mapped[str] = mapped_column(
        ForeignKey("mail_threads.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    assigned_at: Mapped[datetime] = mapped_column(UTCDateTime())


class MailHandlingRow(Base):
    """받은 메일 한 통의 처리 기록 (ADR 0013) — 상태·처리 방법·메모. 이력은 audit_log."""

    __tablename__ = "mail_handling"
    __table_args__ = (
        CheckConstraint(_one_of("status", [s.value for s in HandlingStatus]), name="status"),
        CheckConstraint(
            "method IS NULL OR " + _one_of("method", [m.value for m in ResolutionMethod]),
            name="method",
        ),
    )

    mail_id: Mapped[str] = mapped_column(
        ForeignKey("mails.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(10), index=True)
    method: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())


class MailDigestRow(Base):
    """받은 메일 한 통의 AI 정리 (ADR 0014). data = 정리 결과 JSON. 본문은 저장하지 않는다."""

    __tablename__ = "mail_digests"

    mail_id: Mapped[str] = mapped_column(
        ForeignKey("mails.id", ondelete="CASCADE"), primary_key=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    input_hash: Mapped[str] = mapped_column(String(64))
    used_body: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class AiUsageRow(Base):
    """AI 호출 한 번의 사용량·추정 비용 (ADR 0014) — 하루 예산 계산용."""

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    feature: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_usd: Mapped[float] = mapped_column(Float)


class TodoRow(Base):
    """Todo 한 건 (4-1, ADR 0015). mail_id = 출처 메일 (메일을 지우면 NULL). 이력은 audit_log."""

    __tablename__ = "todos"
    __table_args__ = (
        CheckConstraint(_one_of("owner", [o.value for o in TodoOwner]), name="owner"),
        CheckConstraint(_one_of("status", [s.value for s in TodoStatus]), name="status"),
        CheckConstraint(_one_of("priority", [p.value for p in Priority]), name="priority"),
        CheckConstraint(_one_of("source", [s.value for s in TodoSource]), name="source"),
        Index(None, "status", "due"),
    )

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    owner: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))
    priority: Mapped[str] = mapped_column(String(10))
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    due: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(10))
    mail_id: Mapped[str | None] = mapped_column(
        ForeignKey("mails.id", ondelete="SET NULL"), index=True
    )
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class SuggestionRow(Base):
    """AI 제안 한 건 (ADR 0003·0015). payload = 종류별 내용 JSON. key = 같은 제안 열쇠."""

    __tablename__ = "suggestions"
    __table_args__ = (
        CheckConstraint(_one_of("kind", [k.value for k in SuggestionKind]), name="kind"),
        CheckConstraint(_one_of("status", [s.value for s in SuggestionStatus]), name="status"),
        UniqueConstraint("key"),
        Index(None, "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    mail_id: Mapped[str] = mapped_column(ForeignKey("mails.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    result_id: Mapped[str | None] = mapped_column(String(ID_LEN))


class MailClassificationRow(Base):
    """메일 한 통의 분류 결과와 근거. candidates = [{project_id, score, reasons}]."""

    __tablename__ = "mail_classifications"
    __table_args__ = (
        CheckConstraint(_one_of("category", [c.value for c in MailCategory]), name="category"),
        CheckConstraint(_one_of("verdict", [v.value for v in Verdict]), name="verdict"),
    )

    mail_id: Mapped[str] = mapped_column(
        ForeignKey("mails.id", ondelete="CASCADE"), primary_key=True
    )
    category: Mapped[str] = mapped_column(String(10))
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    verdict: Mapped[str] = mapped_column(String(10))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    classified_at: Mapped[datetime] = mapped_column(UTCDateTime())


class ProjectRow(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(_one_of("status", [s.value for s in ProjectStatus]), name="status"),
        CheckConstraint(_one_of("priority", [p.value for p in Priority]), name="priority"),
        CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR end_date >= start_date", name="period"
        ),
    )

    id: Mapped[str] = mapped_column(String(ID_LEN), primary_key=True)
    code: Mapped[str] = mapped_column(String(50, collation="NOCASE"), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    type: Mapped[str] = mapped_column(String(50), default="")
    status: Mapped[str] = mapped_column(String(20))
    priority: Mapped[str] = mapped_column(String(10))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text, default="")
    notion_url: Mapped[str] = mapped_column(String(500), default="", server_default="")
    sort_order: Mapped[int] = mapped_column(default=0)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())
