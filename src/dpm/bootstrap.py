"""Composition root — 어댑터를 만들고 서비스에 주입한다.

adapters 를 생성하는 곳은 이 모듈 하나뿐이다 (docs/ARCHITECTURE.md 3장).
`dpm` 명령의 진입점도 여기다: 조립한 서비스를 CLI 에 `ctx.obj` 로 넘긴다 (ADR 0005).
모든 구성 요소는 처음 요청될 때 만든다 — `dpm --version` 은 설정·DB·keyring 을 건드리지 않는다.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI
from sqlalchemy import Engine

from dpm import __version__
from dpm.adapters.ai.anthropic_client import AnthropicLLMClient
from dpm.adapters.calendar.ical_source import IcalSource
from dpm.adapters.db.admin import SqliteDatabaseAdmin
from dpm.adapters.db.engine import create_sqlite_engine
from dpm.adapters.db.health import DatabaseCheck
from dpm.adapters.db.migrations import upgrade_to_head
from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.adapters.mail.eml_dir import EmlDirSource
from dpm.adapters.mail.imap_client import ImapConnection, ImaplibConnection
from dpm.adapters.mail.imap_source import ImapSource
from dpm.adapters.scheduler import APSchedulerAdapter
from dpm.adapters.secrets.health import KeyringCheck
from dpm.adapters.secrets.keyring_store import KeyringSecretStore
from dpm.adapters.system import ConfigCheck, WritableDirCheck, probe_port
from dpm.cli import app
from dpm.core.clock import SystemClock
from dpm.core.config import (
    SERVER_HOST,
    MailAccount,
    Settings,
    load_settings,
    resolve_config_path,
)
from dpm.core.errors import (
    AIError,
    CalendarError,
    ConfigError,
    DpmError,
    MailSourceError,
    SecretError,
)
from dpm.core.logging import configure_logging
from dpm.domain.classification import Weights
from dpm.domain.profile import Profile
from dpm.ports.calendar import CalendarSource
from dpm.ports.clock import Clock
from dpm.ports.health import HealthCheck
from dpm.ports.llm import LLMClient
from dpm.ports.mail import MailSource
from dpm.ports.secrets import SecretStore
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.audit import AuditService
from dpm.services.calendar import CalendarService
from dpm.services.contacts import ContactService
from dpm.services.doctor import (
    CalendarCheck,
    DoctorService,
    MailSourceCheck,
    SecretsCheck,
    SkippedCheck,
)
from dpm.services.inbox import InboxService
from dpm.services.jobs import JobRecorder, JobStatusService, WatchedJob
from dpm.services.mail_classify import MailClassifyService
from dpm.services.mail_digest import MailDigestService
from dpm.services.mail_handling import MailHandlingService
from dpm.services.mail_ingest import AccountSource, MailIngestService
from dpm.services.mail_query import MailQueryService
from dpm.services.maintenance import MaintenanceService
from dpm.services.members import ProjectMemberService
from dpm.services.organizations import OrganizationService
from dpm.services.profile import ProfileService
from dpm.services.projects import ProjectService
from dpm.services.secrets import SecretService
from dpm.services.suggestions import SuggestionService
from dpm.services.todos import TodoService
from dpm.services.traits import ProjectTraitService
from dpm.services.transfer import TransferService
from dpm.web.app import Lifecycle, create_app
from dpm.worker.jobs import MAIL_JOB_PREFIX, default_jobs
from dpm.worker.scheduler import JobScheduler

PRE_MIGRATE_DIRNAME = "pre-migrate"
PACKAGE_DIR = Path(__file__).resolve().parent
WEB_APP_FACTORY = "dpm.bootstrap:create_web_app"


class Container:
    def __init__(
        self,
        *,
        config_path: Path | None = None,
        settings: Settings | None = None,
        clock: Clock | None = None,
        secret_store: SecretStore | None = None,
        llm: LLMClient | None = None,
    ) -> None:
        self._config_path = config_path
        self._settings = settings
        self._clock = clock
        self._secret_store = secret_store
        self._llm = llm  # 테스트용 주입. 없으면 설정대로 만든다
        self._secrets: SecretService | None = None
        self._engine: Engine | None = None
        self._uow_factory: UnitOfWorkFactory | None = None
        self._calendar_sources: list[CalendarSource] | None = None

    # ------------------------------------------------------------ 기반

    def config_path(self) -> Path:
        if self._config_path is None:
            self._config_path = resolve_config_path()
        return self._config_path

    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = load_settings(self.config_path())
        return self._settings

    def clock(self) -> Clock:
        if self._clock is None:
            self._clock = SystemClock()
        return self._clock

    # ------------------------------------------------------------ 비밀값

    def secret_store(self) -> SecretStore:
        if self._secret_store is None:
            self._secret_store = KeyringSecretStore()
        return self._secret_store

    def secrets(self) -> SecretService:
        if self._secrets is None:
            self._secrets = SecretService(self.secret_store())
        return self._secrets

    # ------------------------------------------------------------ DB

    def engine(self) -> Engine:
        """DB 를 열고, 필요하면 스냅샷을 만든 뒤 최신 스키마로 올린다."""
        if self._engine is None:
            settings = self.settings()
            engine = create_sqlite_engine(settings.db_path)
            try:
                upgrade_to_head(
                    engine,
                    snapshot_dir=settings.backup_dir / PRE_MIGRATE_DIRNAME,
                    now=self.clock().now(),
                )
            except BaseException:
                engine.dispose()
                raise
            self._engine = engine
        return self._engine

    def uow_factory(self) -> UnitOfWorkFactory:
        if self._uow_factory is None:
            self._uow_factory = SqlAlchemyUnitOfWorkFactory(self.engine())
        return self._uow_factory

    def maintenance(self) -> MaintenanceService:
        settings = self.settings()
        admin = SqliteDatabaseAdmin(
            settings.db_path, snapshot_dir=settings.backup_dir / PRE_MIGRATE_DIRNAME
        )
        return MaintenanceService(
            admin, self.clock(), backup_dir=settings.backup_dir, uow_factory=self.uow_factory
        )

    # ------------------------------------------------------------ 업무

    def projects(self) -> ProjectService:
        return ProjectService(self.uow_factory(), self.clock())

    def organizations(self) -> OrganizationService:
        return OrganizationService(self.uow_factory(), self.clock())

    def contacts(self) -> ContactService:
        return ContactService(self.uow_factory(), self.clock())

    def members(self) -> ProjectMemberService:
        return ProjectMemberService(self.uow_factory(), self.clock())

    def traits(self) -> ProjectTraitService:
        return ProjectTraitService(self.uow_factory(), self.clock())

    def transfer(self) -> TransferService:
        return TransferService(self.uow_factory(), self.clock(), app_version=__version__)

    def profile(self) -> ProfileService:
        me = self.settings().me  # 저장 전 초기값 (ADR 0006)
        seed = Profile.seed(me.name, me.emails)
        return ProfileService(self.uow_factory(), self.clock(), seed=seed)

    def audit(self) -> AuditService:
        return AuditService(self.uow_factory())

    # ------------------------------------------------------------ 점검

    def doctor(self) -> DoctorService:
        checks: list[HealthCheck] = [ConfigCheck(self.config_path())]
        try:
            settings = self.settings()
        except ConfigError:
            reason = "설정 파일을 먼저 고쳐야 함"
            checks += [
                SkippedCheck("데이터 폴더", reason),
                SkippedCheck("DB", reason),
                KeyringCheck(),
                SkippedCheck("비밀값", reason),
            ]
        else:
            checks += [
                WritableDirCheck("데이터 폴더", settings.data_dir),
                WritableDirCheck("백업 폴더", settings.backup_dir),
                DatabaseCheck(settings.db_path),
                KeyringCheck(),
                SecretsCheck(settings, self.secret_store()),
                *self._mail_checks(settings),
                *self._calendar_checks(settings),
            ]
        return DoctorService(checks)

    def _calendar_checks(self, settings: Settings) -> list[HealthCheck]:
        cfg = settings.calendar
        return [
            CalendarCheck(source, self.clock(), tz=self.local_tz(), around=cfg.days_around)
            for source in self.calendar_sources()
        ]

    def _mail_checks(self, settings: Settings) -> list[HealthCheck]:
        sources = {s.name: s for s in self.mail_sources()}
        checks: list[HealthCheck] = []
        for account in settings.mail.accounts:
            source = sources.get(account.name)
            if source is None:
                reason = f"{account.kind} 수집은 아직 지원하지 않음 (eml_dir·imap 만, ADR 0011)"
                checks.append(SkippedCheck(f"메일 '{account.name}'", reason))
            else:
                checks.append(
                    MailSourceCheck(source, self.clock(), recent_days=account.initial_days)
                )
        return checks

    # ------------------------------------------------------------ 메일

    def mail_ingest(self) -> MailIngestService:
        days = {a.name: a.initial_days for a in self.settings().mail.accounts}
        plans = [AccountSource(s, days.get(s.name, 30)) for s in self.mail_sources()]
        return MailIngestService(
            self.uow_factory(),
            self.clock(),
            plans,
            my_addresses=lambda: self.profile().get().emails,
        )

    def mail_classify(self) -> MailClassifyService:
        c = self.settings().mail.classifier
        weights = Weights(**c.model_dump())
        return MailClassifyService(
            self.uow_factory(),
            self.clock(),
            weights,
            my_addresses=lambda: self.profile().get().emails,
        )

    def mail_query(self) -> MailQueryService:
        return MailQueryService(self.uow_factory(), self.clock(), self.mail_sources())

    def mail_handling(self) -> MailHandlingService:
        return MailHandlingService(self.uow_factory(), self.clock())

    def mail_digest(self) -> MailDigestService:
        settings = self.settings()
        ai = settings.ai
        query = self.mail_query()
        return MailDigestService(
            self.uow_factory(),
            self.clock(),
            self.llm_client(),
            body=query.body,
            me=lambda: self.profile().get(),
            model=ai.model_digest,
            send_body=ai.send_body,
            ai_accounts=[a.name for a in settings.mail.accounts if a.ai],
            daily_budget_usd=ai.daily_budget_usd,
            tz=self.local_tz(),
        )

    # ------------------------------------------------------------ Todo·제안함 (ADR 0015)

    def todos(self) -> TodoService:
        return TodoService(self.uow_factory(), self.clock(), tz=self.local_tz())

    def suggestions(self) -> SuggestionService:
        return SuggestionService(self.uow_factory(), self.clock())

    def inbox(self) -> InboxService:
        return InboxService(self.uow_factory())

    def mail_sources(self) -> list[MailSource]:
        """설정의 메일 계정 중 수집할 수 있는 것 — eml_dir (ADR 0009)·imap (ADR 0011)."""
        sources: list[MailSource] = []
        for account in self.settings().mail.accounts:
            folders = account.folders
            if account.kind == "eml_dir" and account.path is not None:
                sources.append(
                    EmlDirSource(account.name, account.path, inbox=folders.inbox, sent=folders.sent)
                )
            elif account.kind == "imap":
                sources.append(
                    ImapSource(
                        account.name,
                        self._imap_connector(account),
                        inbox=folders.inbox,
                        sent=folders.sent,
                    )
                )
        return sources

    def _imap_connector(self, account: MailAccount) -> Callable[[], ImapConnection]:
        """연결할 때마다 keyring 에서 비밀번호를 읽는다 (설정·로그에 남기지 않음)."""
        secret_name = f"mail:{account.name}"

        def connect() -> ImapConnection:
            if not account.user:
                raise MailSourceError(
                    f"메일 계정 '{account.name}': 설정 파일에 user(로그인 주소)가 필요합니다"
                )
            try:
                password = self.secret_store().get(secret_name)
            except SecretError as exc:
                raise MailSourceError(f"비밀번호를 읽을 수 없습니다: {exc}") from exc
            if not password:
                raise MailSourceError(
                    f"메일 계정 '{account.name}' 비밀번호가 없습니다 — dpm secret set {secret_name}"
                )
            return ImaplibConnection.open(account.host, account.user, password)

        return connect

    # ------------------------------------------------------------ AI (ADR 0008·0014)

    def llm_client(self) -> LLMClient | None:
        """설정에서 AI 가 꺼져 있으면 None. claude_cli 는 아직 없다 (ADR 0008)."""
        if self._llm is not None:
            return self._llm
        ai = self.settings().ai
        if not ai.enabled or ai.provider != "anthropic":
            return None
        return AnthropicLLMClient(self._anthropic_key)

    def _anthropic_key(self) -> str:
        """부를 때마다 keyring 에서 읽는다 (설정·로그에 남기지 않음)."""
        try:
            key = self.secret_store().get("anthropic")
        except SecretError as exc:
            raise AIError(f"API 키를 읽을 수 없습니다: {exc}") from exc
        if not key:
            raise AIError("Anthropic API 키가 없습니다 — dpm secret set anthropic")
        return key.strip()

    # ------------------------------------------------------------ 캘린더 (ADR 0012)

    def local_tz(self) -> tzinfo:
        """설정의 시간대, 없으면 이 PC 의 시간대."""
        name = self.settings().calendar.timezone
        if name:
            return ZoneInfo(name)
        local = datetime.now().astimezone().tzinfo
        return local if local is not None else UTC

    def calendar(self) -> CalendarService:
        cfg = self.settings().calendar
        return CalendarService(
            self.calendar_sources(), self.clock(), tz=self.local_tz(), around=cfg.days_around
        )

    def calendar_sources(self) -> list[CalendarSource]:
        """받은 캘린더를 잠깐 기억하도록 Container 가 살아 있는 동안 같은 객체를 쓴다."""
        if self._calendar_sources is None:
            cfg = self.settings().calendar
            sources: list[CalendarSource] = []
            if cfg.enabled:
                sources = [
                    IcalSource(
                        s.name,
                        self._calendar_url(s.name),
                        default_tz=self.local_tz(),
                        expect_name=s.calendar_name,
                    )
                    for s in cfg.sources
                ]
            self._calendar_sources = sources
        return self._calendar_sources

    def _calendar_url(self, name: str) -> Callable[[], str]:
        secret_name = f"calendar:{name}"

        def url() -> str:
            try:
                value = self.secret_store().get(secret_name)
            except SecretError as exc:
                raise CalendarError(f"비공개 주소를 읽을 수 없습니다: {exc}") from exc
            if not value:
                raise CalendarError(f"비공개 주소가 없습니다 — dpm secret set {secret_name}")
            return value.strip()

        return url

    # ------------------------------------------------------------ 주기 작업

    def job_recorder(self) -> JobRecorder:
        return JobRecorder(self.uow_factory(), self.clock())

    def _scheduled_mail_accounts(self) -> list[tuple[str, int]]:
        """주기 수집하는 메일 계정 — (이름, 주기 분). 수집할 수 없는 kind 는 뺀다."""
        sources = {s.name for s in self.mail_sources()}
        return [
            (a.name, a.interval_min) for a in self.settings().mail.accounts if a.name in sources
        ]

    def job_status(self) -> JobStatusService:
        watched = [
            WatchedJob(MAIL_JOB_PREFIX + name, f"메일 수집 · {name}", timedelta(minutes=minutes))
            for name, minutes in self._scheduled_mail_accounts()
        ]
        return JobStatusService(self.uow_factory(), self.clock(), watched)

    def scheduler(self) -> JobScheduler:
        accounts = self._scheduled_mail_accounts()
        jobs = default_jobs(
            mail=self.mail_ingest,
            accounts=accounts,
            classify=self.mail_classify,
            digest=self._auto_digest() if self.settings().ai.digest_auto else None,
        )
        return JobScheduler(APSchedulerAdapter(), self.job_recorder, jobs)

    def _auto_digest(self) -> Callable[[], str]:
        """수집 끝의 자동 정리 (ADR 0016) — 계정이 여럿이어도 한 번에 한 작업만 돌게 잠근다."""
        lock = threading.Lock()
        limit = self.settings().ai.digest_auto_max

        def run() -> str:
            if not lock.acquire(blocking=False):
                return ""  # 다른 계정 수집이 정리하는 중
            try:
                return self.mail_digest().auto(limit=limit)
            finally:
                lock.release()

        return run

    # ------------------------------------------------------------ 웹

    def web_app(self, *, background: bool = False) -> FastAPI:
        """background=True 면 서버 수명에 맞춰 스케줄러를 돌리고 종료 시 DB 를 닫는다."""
        lifecycle: list[Lifecycle] = [self.scheduler(), _Closer(self)] if background else []
        return create_app(self, lifecycle=lifecycle)

    def server_running(self) -> bool:
        """설정 포트에서 dpm 서버가 돌고 있는지 (다른 프로그램이 쓰는 경우는 False)."""
        try:
            port = self.settings().server.port
        except ConfigError:
            return False
        return probe_port(SERVER_HOST, port) == "dpm"

    def serve(self, *, port: int | None, reload: bool) -> None:
        settings = self.settings()  # 설정 문제는 서버를 띄우기 전에 알린다
        port = port or settings.server.port
        if not 1024 <= port <= 65535:
            raise DpmError(f"포트는 1024~65535 사이여야 합니다: {port}")
        state = probe_port(SERVER_HOST, port)
        if state == "dpm":
            raise DpmError(f"dpm 이 이미 http://{SERVER_HOST}:{port} 에서 실행 중입니다")
        if state == "other":
            raise DpmError(
                f"포트 {port} 를 다른 프로그램이 쓰고 있습니다. "
                "--port 로 다른 포트를 지정하거나 설정 파일의 [server] port 를 바꾸세요."
            )
        configure_logging(logging.INFO)
        uvicorn.run(
            WEB_APP_FACTORY,
            factory=True,
            host=SERVER_HOST,
            port=port,
            reload=reload,
            reload_dirs=[str(PACKAGE_DIR)] if reload else None,
            log_config=None,  # configure_logging 설정을 그대로 쓴다
            server_header=False,
            proxy_headers=False,
        )

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            self._uow_factory = None


class _Closer:
    """서버 종료 시 DB 연결을 닫는다."""

    def __init__(self, container: Container) -> None:
        self._container = container

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self._container.close()


def create_web_app() -> FastAPI:
    """uvicorn factory (`dpm serve`, --reload 의 자식 프로세스에서도 호출된다)."""
    configure_logging(logging.INFO)
    return Container().web_app(background=True)


def main() -> None:
    """`dpm` 콘솔 스크립트 진입점."""
    configure_logging(logging.WARNING)
    container = Container()
    try:
        app(obj=container)
    finally:
        container.close()
