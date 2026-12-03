"""`dpm secret set/get/delete` 테스트 — 가짜 저장소를 주입한 Container 로 실행한다."""

from __future__ import annotations

import pytest
from click.testing import Result
from typer.testing import CliRunner

from dpm.adapters.secrets.keyring_store import KeyringSecretStore
from dpm.bootstrap import Container
from dpm.cli import EXIT_ERROR, EXIT_NOT_FOUND, app
from tests.fakes.secrets import InMemorySecretStore

runner = CliRunner()


@pytest.fixture
def store() -> InMemorySecretStore:
    return InMemorySecretStore()


def invoke(store: InMemorySecretStore, *args: str, input: str | None = None) -> Result:
    return runner.invoke(app, ["secret", *args], input=input, obj=Container(secret_store=store))


# ---------------------------------------------------------------- set


def test_set은_숨김_입력과_확인을_거쳐_저장한다(store: InMemorySecretStore) -> None:
    result = invoke(store, "set", "mail:회사", input="s3cret\ns3cret\n")

    assert result.exit_code == 0, result.output
    assert store.data == {"mail:회사": "s3cret"}
    assert "저장함: mail:회사" in result.output
    assert "s3cret" not in result.output


def test_set_확인값이_다르면_다시_묻는다(store: InMemorySecretStore) -> None:
    result = invoke(store, "set", "imap", input="a\nb\nc\nc\n")

    assert result.exit_code == 0, result.output
    assert store.data == {"imap": "c"}


def test_set_stdin_옵션은_첫_줄을_값으로_쓴다(store: InMemorySecretStore) -> None:
    result = invoke(store, "set", "anthropic", "--stdin", input="sk-test-123\r\n")

    assert result.exit_code == 0, result.output
    assert store.data == {"anthropic": "sk-test-123"}
    assert "sk-test-123" not in result.output


def test_set_빈_값은_오류(store: InMemorySecretStore) -> None:
    result = invoke(store, "set", "imap", "--stdin", input="\n")

    assert result.exit_code == EXIT_ERROR
    assert store.data == {}


def test_set_잘못된_이름은_오류(store: InMemorySecretStore) -> None:
    result = invoke(store, "set", "a b", "--stdin", input="pw\n")

    assert result.exit_code == EXIT_ERROR
    assert "이름이 올바르지 않습니다" in result.output


# ---------------------------------------------------------------- get


def test_get은_값을_출력하지_않고_존재만_알린다() -> None:
    store = InMemorySecretStore({"imap": "VALUE-NOT-SHOWN"})

    result = invoke(store, "get", "imap")

    assert result.exit_code == 0
    assert result.output.strip() == "있음: imap"
    assert "VALUE-NOT-SHOWN" not in result.output


def test_get_없으면_종료코드_1(store: InMemorySecretStore) -> None:
    result = invoke(store, "get", "imap")

    assert result.exit_code == EXIT_NOT_FOUND
    assert result.output.strip() == "없음: imap"


def test_저장소_오류는_메시지와_종료코드_2() -> None:
    result = invoke(InMemorySecretStore(broken=True), "get", "imap")

    assert result.exit_code == EXIT_ERROR
    assert "오류: 가짜 저장소 고장" in result.output


# ---------------------------------------------------------------- delete


def test_delete는_지우고_알린다() -> None:
    store = InMemorySecretStore({"imap": "pw"})

    result = invoke(store, "delete", "imap")

    assert result.exit_code == 0
    assert result.output.strip() == "삭제함: imap"
    assert store.data == {}


def test_delete_없으면_종료코드_1(store: InMemorySecretStore) -> None:
    result = invoke(store, "delete", "imap")

    assert result.exit_code == EXIT_NOT_FOUND
    assert result.output.strip() == "없음: imap"


# ---------------------------------------------------------------- 조립


def test_기본_Container는_keyring_저장소를_쓴다() -> None:
    assert isinstance(Container().secret_store(), KeyringSecretStore)
