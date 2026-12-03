"""`dpm doctor` — 점검 항목을 실행해 결과를 모은다."""

from __future__ import annotations

from collections.abc import Sequence

from dpm.core.config import Settings
from dpm.core.errors import SecretError
from dpm.domain.health import CheckResult, CheckStatus
from dpm.ports.health import HealthCheck
from dpm.ports.secrets import SecretStore


def required_secrets(settings: Settings) -> list[tuple[str, str]]:
    """설정상 필요한 비밀값 (이름, 용도)."""
    needed = [
        (f"mail:{account.name}", f"메일 계정 '{account.name}' 비밀번호")
        for account in settings.mail.accounts
        if account.kind == "imap"
    ]
    if settings.ai.enabled and settings.ai.provider == "anthropic":
        needed.append(("anthropic", "Anthropic API 키"))
    return needed


class SecretsCheck:
    name = "비밀값"

    def __init__(self, settings: Settings, store: SecretStore) -> None:
        self._settings = settings
        self._store = store

    def run(self) -> CheckResult:
        needed = required_secrets(self._settings)
        if not needed:
            return CheckResult(self.name, CheckStatus.OK, "설정상 필요한 비밀값 없음")
        try:
            missing = [(n, why) for n, why in needed if self._store.get(n) is None]
        except SecretError as exc:
            return CheckResult(self.name, CheckStatus.FAIL, f"확인할 수 없음: {exc}")
        if not missing:
            return CheckResult(self.name, CheckStatus.OK, f"{len(needed)}개 모두 등록됨")
        names = ", ".join(f"{n}({why})" for n, why in missing)
        hints = " ; ".join(f"dpm secret set {n}" for n, _ in missing)
        return CheckResult(self.name, CheckStatus.WARN, f"없음: {names}", hints)


class SkippedCheck:
    """앞선 점검이 실패해 실행할 수 없는 항목."""

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self._reason = reason

    def run(self) -> CheckResult:
        return CheckResult(self.name, CheckStatus.WARN, f"건너뜀 — {self._reason}")


class DoctorService:
    def __init__(self, checks: Sequence[HealthCheck]) -> None:
        self._checks = list(checks)

    def run(self) -> list[CheckResult]:
        results = []
        for check in self._checks:
            try:
                results.append(check.run())
            except Exception as exc:  # 점검 하나의 버그가 전체 점검을 멈추지 않게
                results.append(
                    CheckResult(check.name, CheckStatus.FAIL, f"점검 중 오류: {type(exc).__name__}")
                )
        return results
