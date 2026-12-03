"""`SecretStore` 의 keyring 구현 (Windows: 자격 증명 관리자)."""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, NoKeyringError, PasswordDeleteError

from dpm.core.errors import SecretStoreError

DEFAULT_SERVICE = "dpm"


class KeyringSecretStore:
    """keyring 에 `(service, name)` 쌍으로 저장한다."""

    def __init__(self, service: str = DEFAULT_SERVICE) -> None:
        self._service = service

    def get(self, name: str) -> str | None:
        try:
            return keyring.get_password(self._service, name)
        except KeyringError as exc:
            raise _wrap(exc, "읽기", name) from exc

    def set(self, name: str, value: str) -> None:
        try:
            keyring.set_password(self._service, name, value)
        except KeyringError as exc:
            raise _wrap(exc, "저장", name) from exc

    def delete(self, name: str) -> bool:
        if self.get(name) is None:
            return False
        try:
            keyring.delete_password(self._service, name)
        except PasswordDeleteError:  # 확인 직후 다른 곳에서 지워진 경우
            return False
        except KeyringError as exc:
            raise _wrap(exc, "삭제", name) from exc
        return True


def _wrap(exc: KeyringError, action: str, name: str) -> SecretStoreError:
    # 라이브러리 메시지에는 값이 들어가지 않지만, 혹시 몰라 예외 종류만 남긴다
    if isinstance(exc, NoKeyringError):
        return SecretStoreError(
            f"비밀값 저장소를 찾을 수 없습니다 ({action}: {name}). "
            "Windows 자격 증명 관리자 또는 OS 키체인이 필요합니다."
        )
    return SecretStoreError(f"비밀값 {action} 실패: {name} ({type(exc).__name__})")
