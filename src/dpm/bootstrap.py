"""Composition root — 어댑터를 만들고 서비스에 주입한다.

adapters 를 생성하는 곳은 이 모듈 하나뿐이다 (docs/ARCHITECTURE.md 3장).
`dpm` 명령의 진입점도 여기다: 조립한 서비스를 CLI 에 `ctx.obj` 로 넘긴다 (ADR 0005).
모든 구성 요소는 처음 요청될 때 만든다 — `dpm --version` 은 설정·DB·keyring 을 건드리지 않는다.
"""

from __future__ import annotations

from fastapi import FastAPI
from sqlalchemy import Engine

from dpm.adapters.db.engine import create_sqlite_engine
from dpm.adapters.db.migrations import upgrade_to_head
from dpm.adapters.db.uow import SqlAlchemyUnitOfWorkFactory
from dpm.adapters.secrets.keyring_store import KeyringSecretStore
from dpm.cli import app
from dpm.core.clock import SystemClock
from dpm.core.config import Settings, load_settings
from dpm.ports.clock import Clock
from dpm.ports.secrets import SecretStore
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.secrets import SecretService
from dpm.web.app import create_app

PRE_MIGRATE_DIRNAME = "pre-migrate"


class Container:
    def __init__(
        self,
        *,
        settings: Settings | None = None,
        clock: Clock | None = None,
        secret_store: SecretStore | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._secret_store = secret_store
        self._secrets: SecretService | None = None
        self._engine: Engine | None = None
        self._uow_factory: UnitOfWorkFactory | None = None

    # ------------------------------------------------------------ 기반

    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = load_settings()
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

    # ------------------------------------------------------------ 웹

    def web_app(self) -> FastAPI:
        return create_app(self)

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            self._uow_factory = None


def main() -> None:
    """`dpm` 콘솔 스크립트 진입점."""
    container = Container()
    try:
        app(obj=container)
    finally:
        container.close()
