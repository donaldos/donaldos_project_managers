"""`dpm doctor` 서비스 — 점검 실행과 비밀값 요구 사항."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from dpm.core.config import AIConfig, MailAccount, MailConfig, Settings
from dpm.core.errors import MailSourceError
from dpm.domain.health import CheckResult, CheckStatus, overall
from dpm.domain.mail import FetchBatch, FolderStat, MailFolderRole, SourceProbe
from dpm.services.doctor import DoctorService, MailSourceCheck, SecretsCheck, required_secrets
from tests.fakes.clock import DEFAULT_NOW, FixedClock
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


# ---------------------------------------------------------------- 메일 소스


class FakeMailSource:
    name = "회사"

    def __init__(self, probe: SourceProbe | None = None, error: str = "") -> None:
        self._probe = probe
        self._error = error
        self.calls: list[tuple[datetime, int]] = []

    def fetch(self, cursor: str | None, **kw: object) -> FetchBatch:
        raise AssertionError("점검은 수집하지 않는다")

    def probe(self, *, now: datetime, recent_days: int) -> SourceProbe:
        self.calls.append((now, recent_days))
        if self._error:
            raise MailSourceError(self._error)
        assert self._probe is not None
        return self._probe


def probe_of(*, sent: str | None = "Sent", sample_ok: bool = True, count: int = 3) -> SourceProbe:
    return SourceProbe(
        folders=(
            FolderStat(MailFolderRole.INBOX, "Inbox", count),
            FolderStat(MailFolderRole.SENT, sent, 1 if sent else 0),
        ),
        recent=2,
        newest_at=DEFAULT_NOW,
        sample_ok=sample_ok,
        notes=() if sent else ("보낸편지함 폴더를 찾지 못함 (auto)",),
    )


def test_메일_소스_정상이면_폴더별_수와_최근_수() -> None:
    fake = FakeMailSource(probe_of())

    result = MailSourceCheck(fake, FixedClock(), recent_days=30).run()

    assert result.status is CheckStatus.OK
    assert result.name == "메일 '회사'"
    assert "받은편지함(Inbox) 3개" in result.detail
    assert "보낸편지함(Sent) 1개" in result.detail
    assert "최근 30일 2개" in result.detail
    assert fake.calls == [(DEFAULT_NOW, 30)]


@pytest.mark.parametrize(
    ("probe", "problem"),
    [
        (probe_of(sent=None), "보낸편지함 폴더를 찾지 못함"),
        (probe_of(sample_ok=False), "헤더를 읽지 못함"),
        (probe_of(count=0, sent=None), "eml 파일이 없음"),
    ],
)
def test_메일_소스_문제는_경고(probe: SourceProbe, problem: str) -> None:
    result = MailSourceCheck(FakeMailSource(probe), FixedClock(), recent_days=30).run()

    assert result.status is CheckStatus.WARN
    assert problem in result.detail
    assert "folders" in result.hint


def test_메일_폴더가_없으면_실패() -> None:
    fake = FakeMailSource(error="메일 폴더가 없습니다: X")

    result = MailSourceCheck(fake, FixedClock(), recent_days=30).run()

    assert result.status is CheckStatus.FAIL
    assert "메일 폴더가 없습니다" in result.detail


def test_eml_폴더_계정은_비밀번호가_필요없다() -> None:
    settings = Settings(
        mail=MailConfig(accounts=[MailAccount(name="회사", kind="eml_dir", path=Path("m"))]),
        ai=AIConfig(enabled=False),
    )

    assert required_secrets(settings) == []


def test_overall_모두_정상이면_OK() -> None:
    assert overall([CheckResult("a", CheckStatus.OK, "")]) is CheckStatus.OK
    assert overall([]) is CheckStatus.OK
