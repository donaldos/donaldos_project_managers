"""`dpm doctor` 서비스 — 점검 실행과 비밀값 요구 사항."""

from __future__ import annotations

from dpm.core.config import AIConfig, MailAccount, MailConfig, Settings
from dpm.domain.health import CheckResult, CheckStatus, overall
from dpm.services.doctor import DoctorService, SecretsCheck, required_secrets
from tests.fakes.secrets import InMemorySecretStore


def settings_with(*, provider: str = "none", accounts: int = 1) -> Settings:
    return Settings(
        mail=MailConfig(
            accounts=[MailAccount(name=f"계정{i}", host="imap.x") for i in range(accounts)]
        ),
        ai=AIConfig(enabled=provider != "none", provider=provider),  # type: ignore[arg-type]
    )


class StaticCheck:
    def __init__(self, name: str, status: CheckStatus) -> None:
        self.name = name
        self._status = status

    def run(self) -> CheckResult:
        return CheckResult(self.name, self._status, "d")


class ExplodingCheck:
    name = "버그"

    def run(self) -> CheckResult:
        raise ZeroDivisionError("점검 코드 버그")


# ---------------------------------------------------------------- 필요한 비밀값


def test_imap_계정과_anthropic_키가_필요하다() -> None:
    names = [n for n, _ in required_secrets(settings_with(provider="anthropic", accounts=2))]

    assert names == ["mail:계정0", "mail:계정1", "anthropic"]


def test_AI를_끄거나_claude_cli면_API_키가_필요없다() -> None:
    assert required_secrets(settings_with(provider="none", accounts=0)) == []
    assert required_secrets(settings_with(provider="claude_cli", accounts=0)) == []


def test_비밀값이_모두_있으면_OK() -> None:
    store = InMemorySecretStore({"mail:계정0": "pw"})

    result = SecretsCheck(settings_with(), store).run()

    assert result.status is CheckStatus.OK


def test_빠진_비밀값은_경고와_등록_명령을_알려준다() -> None:
    result = SecretsCheck(settings_with(provider="anthropic"), InMemorySecretStore()).run()

    assert result.status is CheckStatus.WARN
    assert "mail:계정0" in result.detail
    assert "dpm secret set anthropic" in result.hint


def test_저장소를_쓸_수_없으면_FAIL() -> None:
    result = SecretsCheck(settings_with(), InMemorySecretStore(broken=True)).run()

    assert result.status is CheckStatus.FAIL


# ---------------------------------------------------------------- 실행


def test_모든_점검을_순서대로_실행한다() -> None:
    checks = [StaticCheck("a", CheckStatus.OK), StaticCheck("b", CheckStatus.WARN)]

    results = DoctorService(checks).run()

    assert [r.name for r in results] == ["a", "b"]
    assert overall(results) is CheckStatus.WARN


def test_점검_하나가_예외를_내도_나머지는_실행된다() -> None:
    results = DoctorService([ExplodingCheck(), StaticCheck("다음", CheckStatus.OK)]).run()

    assert results[0].status is CheckStatus.FAIL
    assert "ZeroDivisionError" in results[0].detail
    assert results[1].status is CheckStatus.OK
    assert overall(results) is CheckStatus.FAIL


def test_overall_모두_정상이면_OK() -> None:
    assert overall([CheckResult("a", CheckStatus.OK, "")]) is CheckStatus.OK
    assert overall([]) is CheckStatus.OK
