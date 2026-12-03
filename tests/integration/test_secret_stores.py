"""`SecretStore` 구현 계약 테스트 — 가짜와 keyring 어댑터가 같은 동작을 하는지.

keyring 어댑터는 메모리 백엔드를 끼워 OS 자격 증명 저장소를 건드리지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterator

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.backends import fail
from keyring.errors import KeyringError, PasswordDeleteError

from dpm.adapters.secrets.keyring_store import KeyringSecretStore
from dpm.core.errors import SecretStoreError
from dpm.ports.secrets import SecretStore
from tests.fakes.secrets import InMemorySecretStore


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.store.pop((service, username), None) is None:
            raise PasswordDeleteError("없음")


class BrokenKeyring(MemoryKeyring):
    def get_password(self, service: str, username: str) -> str | None:
        raise KeyringError("백엔드 내부 오류 TOPSECRET")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise KeyringError("백엔드 내부 오류 TOPSECRET")


@pytest.fixture
def use_keyring() -> Iterator[None]:
    """테스트 동안만 keyring 백엔드를 바꾼다."""
    original = keyring.get_keyring()
    yield
    keyring.set_keyring(original)


@pytest.fixture
def memory_keyring(use_keyring: None) -> MemoryKeyring:
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    return backend


@pytest.fixture(params=["fake", "keyring"])
def store(request: pytest.FixtureRequest) -> SecretStore:
    if request.param == "fake":
        return InMemorySecretStore()
    request.getfixturevalue("memory_keyring")
    return KeyringSecretStore(service="dpm-test")


# ---------------------------------------------------------------- 계약


def test_없는_이름은_None(store: SecretStore) -> None:
    assert store.get("imap") is None


def test_저장한_값을_읽는다(store: SecretStore) -> None:
    store.set("mail:회사", "p@ss 워드")

    assert store.get("mail:회사") == "p@ss 워드"


def test_다시_저장하면_덮어쓴다(store: SecretStore) -> None:
    store.set("imap", "old")
    store.set("imap", "new")

    assert store.get("imap") == "new"


def test_삭제하면_True_그리고_사라진다(store: SecretStore) -> None:
    store.set("imap", "pw")

    assert store.delete("imap") is True
    assert store.get("imap") is None


def test_없는_값_삭제는_False(store: SecretStore) -> None:
    assert store.delete("imap") is False


# ---------------------------------------------------------------- keyring 어댑터 고유


def test_서비스_이름으로_구분해_저장한다(memory_keyring: MemoryKeyring) -> None:
    KeyringSecretStore(service="dpm-test").set("imap", "pw")

    assert memory_keyring.store == {("dpm-test", "imap"): "pw"}
    assert KeyringSecretStore(service="other").get("imap") is None


def test_기본_서비스_이름은_dpm(memory_keyring: MemoryKeyring) -> None:
    KeyringSecretStore().set("imap", "pw")

    assert ("dpm", "imap") in memory_keyring.store


def test_keyring_저장소가_없으면_SecretStoreError(use_keyring: None) -> None:
    keyring.set_keyring(fail.Keyring())

    with pytest.raises(SecretStoreError, match="찾을 수 없습니다"):
        KeyringSecretStore().get("imap")


@pytest.mark.parametrize("call", ["get", "set", "delete"])
def test_keyring_오류는_감싸고_라이브러리_메시지는_내보내지_않는다(
    use_keyring: None, call: str
) -> None:
    keyring.set_keyring(BrokenKeyring())
    store = KeyringSecretStore()

    with pytest.raises(SecretStoreError) as info:
        if call == "set":
            store.set("imap", "pw")
        else:
            getattr(store, call)("imap")

    assert "TOPSECRET" not in str(info.value)
    assert "imap" in str(info.value)
