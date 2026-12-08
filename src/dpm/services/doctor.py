"""`dpm doctor` — 점검 항목을 실행해 결과를 모은다."""

from __future__ import annotations

from collections.abc import Sequence

from dpm.core.config import Settings
from dpm.core.errors import MailSourceError, SecretError
from dpm.domain.health import CheckResult, CheckStatus
from dpm.ports.clock import Clock
from dpm.ports.health import HealthCheck
from dpm.ports.mail import MailSource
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


class MailSourceCheck:
    """메일 소스를 읽기 전용으로 점검한다 (ADR 0009).

    폴더별 수, 첫 수집 기간 안의 수, 가장 최근 메일 하나의 헤더를 읽을 수 있는지.
    """

    def __init__(self, source: MailSource, clock: Clock, *, recent_days: int) -> None:
        self.name = f"메일 '{source.name}'"
        self._source = source
        self._clock = clock
        self._days = recent_days

    def run(self) -> CheckResult:
        try:
            probe = self._source.probe(now=self._clock.now(), recent_days=self._days)
        except MailSourceError as exc:
            hint = "설정 파일의 path(eml_dir) 또는 host·user·비밀번호(imap) 확인"
            return CheckResult(self.name, CheckStatus.FAIL, str(exc), hint)
        parts = [f"{f.role.label}({f.location}) {f.count}개" for f in probe.folders if f.location]
        parts.append(f"최근 {self._days}일 {probe.recent}개")
        if probe.newest_at is not None:
            parts.append(f"마지막 메일 {probe.newest_at.astimezone():%Y-%m-%d %H:%M}")
        detail = " · ".join(parts)
        problems = list(probe.notes)
        if probe.total == 0:
            problems.append("메일이 없음")
        elif not probe.sample_ok:
            problems.append("가장 최근 메일의 헤더를 읽지 못함")
        if problems:
            hint = "설정의 folders(inbox·sent) 이름 확인"
            return CheckResult(
                self.name, CheckStatus.WARN, f"{detail} — {'; '.join(problems)}", hint
            )
        return CheckResult(self.name, CheckStatus.OK, detail)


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
