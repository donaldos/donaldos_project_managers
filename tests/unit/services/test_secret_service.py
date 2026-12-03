"""`SecretService` 테스트 (가짜 저장소)."""

from __future__ import annotations

import pytest

from dpm.core.errors import InvalidSecretNameError, SecretError, SecretStoreError
from dpm.services.secrets import SecretService, validate_secret_name
from tests.fakes.secrets import InMemorySecretStore


@pytest.fixture
def store() -> InMemorySecretStore:
    return InMemorySecretStore()


@pytest.fixture
def service(store: InMemorySecretStore) -> SecretService:
    return SecretService(store)


def test_저장하고_존재를_확인한다(service: SecretService, store: InMemorySecretStore) -> None:
    service.set("imap", "pw")

    assert service.exists("imap") is True
    assert store.data == {"imap": "pw"}


def test_없는_이름은_존재하지_않음(service: SecretService) -> None:
    assert service.exists("imap") is False


def test_삭제_결과를_돌려준다(service: SecretService) -> None:
    service.set("imap", "pw")

    assert service.delete("imap") is True
    assert service.delete("imap") is False


def test_빈_값은_저장하지_않는다(service: SecretService, store: InMemorySecretStore) -> None:
    with pytest.raises(SecretError, match="빈 값"):
        service.set("imap", "")

    assert store.data == {}


def test_저장소_오류는_그대로_도메인_예외로_올라온다() -> None:
    service = SecretService(InMemorySecretStore(broken=True))

    with pytest.raises(SecretStoreError):
        service.exists("imap")


@pytest.mark.parametrize(
    "name", ["imap", "anthropic", "mail:회사", "google.oauth", "me@company.com", "a-b_c"]
)
def test_허용되는_이름(name: str) -> None:
    assert validate_secret_name(name) == name


@pytest.mark.parametrize("name", ["", " ", "mail 회사", "a/b", "imap\n", "x" * 129], ids=repr)
def test_허용되지_않는_이름(service: SecretService, name: str) -> None:
    with pytest.raises(InvalidSecretNameError):
        service.exists(name)
