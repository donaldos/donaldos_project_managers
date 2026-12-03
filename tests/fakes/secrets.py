"""`SecretStore` 메모리 구현."""

from __future__ import annotations

from dpm.core.errors import SecretStoreError


class InMemorySecretStore:
    """dict 에 보관한다. `broken=True` 면 모든 호출이 저장소 오류를 낸다."""

    def __init__(self, initial: dict[str, str] | None = None, *, broken: bool = False) -> None:
        self.data: dict[str, str] = dict(initial or {})
        self.broken = broken

    def _check(self) -> None:
        if self.broken:
            raise SecretStoreError("가짜 저장소 고장")

    def get(self, name: str) -> str | None:
        self._check()
        return self.data.get(name)

    def set(self, name: str, value: str) -> None:
        self._check()
        self.data[name] = value

    def delete(self, name: str) -> bool:
        self._check()
        return self.data.pop(name, None) is not None
