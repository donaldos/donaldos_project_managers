"""점검 항목 포트 (`dpm doctor`)."""

from typing import Protocol

from dpm.domain.health import CheckResult


class HealthCheck(Protocol):
    @property
    def name(self) -> str: ...

    def run(self) -> CheckResult:
        """상태를 점검한다. 아무것도 바꾸지 않는다(읽기 전용)."""
        ...
