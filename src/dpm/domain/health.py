"""점검(doctor) 결과."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"  # 동작은 하지만 확인이 필요함
    FAIL = "fail"  # 이대로는 동작하지 않음


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str
    hint: str = ""  # 사용자가 할 일 (예: "dpm init")


def overall(results: list[CheckResult]) -> CheckStatus:
    """가장 나쁜 상태."""
    statuses = {r.status for r in results}
    for status in (CheckStatus.FAIL, CheckStatus.WARN):
        if status in statuses:
            return status
    return CheckStatus.OK
