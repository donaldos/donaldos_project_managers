"""비밀값 저장소 포트."""

from typing import Protocol


class SecretStore(Protocol):
    """이름으로 비밀값(비밀번호·API 키·토큰)을 보관한다.

    구현은 저장소 오류를 `dpm.core.errors.SecretStoreError` 로 감싸서 올린다.
    """

    def get(self, name: str) -> str | None:
        """값을 돌려준다. 없으면 None."""
        ...

    def set(self, name: str, value: str) -> None:
        """값을 저장한다. 이미 있으면 덮어쓴다."""
        ...

    def delete(self, name: str) -> bool:
        """값을 지운다. 지웠으면 True, 원래 없었으면 False."""
        ...
