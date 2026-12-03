"""Composition root — 어댑터를 만들고 서비스에 주입한다.

adapters 를 생성하는 곳은 이 모듈 하나뿐이다 (docs/ARCHITECTURE.md 3장).
`dpm` 명령의 진입점도 여기다: 조립한 서비스를 CLI 에 `ctx.obj` 로 넘긴다 (ADR 0005).
"""

from __future__ import annotations

from dpm.adapters.secrets.keyring_store import KeyringSecretStore
from dpm.cli import app
from dpm.ports.secrets import SecretStore
from dpm.services.secrets import SecretService


class Container:
    """서비스를 처음 요청될 때 만든다. `dpm --version` 처럼 필요 없는 명령은 비용이 없다."""

    def __init__(self, *, secret_store: SecretStore | None = None) -> None:
        self._secret_store = secret_store
        self._secrets: SecretService | None = None

    def secret_store(self) -> SecretStore:
        if self._secret_store is None:
            self._secret_store = KeyringSecretStore()
        return self._secret_store

    def secrets(self) -> SecretService:
        if self._secrets is None:
            self._secrets = SecretService(self.secret_store())
        return self._secrets


def main() -> None:
    """`dpm` 콘솔 스크립트 진입점."""
    app(obj=Container())
