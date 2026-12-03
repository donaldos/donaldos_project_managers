"""비밀값 관리 유스케이스 (`dpm secret ...`)."""

from __future__ import annotations

import re

from dpm.core.errors import InvalidSecretNameError, SecretError
from dpm.ports.secrets import SecretStore

# 예: imap, anthropic, mail:회사, google.oauth — 한글 허용, 공백 불가
_NAME_RE = re.compile(r"^[\w.:@-]{1,128}$")


def validate_secret_name(name: str) -> str:
    if not _NAME_RE.fullmatch(name):
        raise InvalidSecretNameError(
            f"비밀값 이름이 올바르지 않습니다: {name!r} (1~128자, 문자·숫자·밑줄과 . : @ - 만 사용)"
        )
    return name


class SecretService:
    """비밀값을 저장·확인·삭제한다. 값을 화면·로그로 내보내는 기능은 두지 않는다."""

    def __init__(self, store: SecretStore) -> None:
        self._store = store

    def set(self, name: str, value: str) -> None:
        validate_secret_name(name)
        if not value:
            raise SecretError(f"빈 값은 저장할 수 없습니다: {name}")
        self._store.set(name, value)

    def exists(self, name: str) -> bool:
        validate_secret_name(name)
        return self._store.get(name) is not None

    def delete(self, name: str) -> bool:
        validate_secret_name(name)
        return self._store.delete(name)
