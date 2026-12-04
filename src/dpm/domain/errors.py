"""domain 규칙 위반 예외.

계층 규칙상 domain 은 `dpm.core` 를 import 할 수 없으므로 여기서 따로 정의한다.
서비스는 이 예외를 그대로 올리고, 웹·CLI 는 `dpm.core.errors.DpmError` 와 함께 받아
사용자에게 보여 준다.
"""

from __future__ import annotations

from collections.abc import Mapping


class DomainError(Exception):
    """업무 규칙 위반의 기반. 메시지는 사용자에게 그대로 보여 줄 수 있는 한국어."""


class InvalidInputError(DomainError):
    """입력값 검증 실패. `errors` 는 {필드 이름: 메시지} — 폼에서 필드 옆에 표시한다."""

    def __init__(self, errors: Mapping[str, str]) -> None:
        if not errors:
            raise ValueError("errors 가 비어 있습니다")
        self.errors: dict[str, str] = dict(errors)
        super().__init__(" / ".join(self.errors.values()))


class InvalidStateError(DomainError):
    """지금 상태에서는 할 수 없는 동작 (예: 보관하지 않은 항목의 완전 삭제)."""
