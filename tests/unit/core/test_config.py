"""`dpm.core.config` 테스트 — 모든 파일은 pytest 임시 폴더에만 만든다."""

from __future__ import annotations

from pathlib import Path

import pytest
from platformdirs import user_config_path, user_data_path

from dpm.core.config import (
    CONFIG_ENV_VAR,
    SERVER_HOST,
    default_config_path,
    load_settings,
    resolve_config_path,
)
from dpm.core.errors import ConfigError, ConfigNotFoundError

REPO_ROOT = Path(__file__).resolve().parents[3]

ARCHITECTURE_EXAMPLE = """
[me]
name = "홍길동"
emails = ["me@company.com", "me.alias@company.com"]

[server]
port = 8765

[paths]
data_dir = ""
backup_dir = ""

[[mail.accounts]]
name = "회사"
kind = "imap"
host = "imap.example.com"
user = "me@company.com"
folders = { inbox = "INBOX", sent = "auto" }
interval_min = 10

[ai]
enabled = true
provider = "anthropic"
model_fast = "claude-haiku-4-5"
send_body = true
daily_budget_usd = 1.0

[calendar]
enabled = false

[notify.slack]
enabled = false
"""


def write_config(tmp_path: Path, text: str, *, name: str = "config.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- 파일 위치


def test_기본_경로는_platformdirs_사용자_설정_폴더다() -> None:
    expected = user_config_path("dpm", appauthor=False) / "config.toml"

    assert default_config_path() == expected
    assert resolve_config_path({}) == expected


def test_DPM_CONFIG_환경변수가_있으면_그_경로를_쓴다(tmp_path: Path) -> None:
    target = tmp_path / "다른곳" / "my.toml"

    assert resolve_config_path({CONFIG_ENV_VAR: str(target)}) == target


def test_DPM_CONFIG_상대경로는_현재_폴더_기준으로_푼다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert resolve_config_path({CONFIG_ENV_VAR: "conf/dpm.toml"}) == tmp_path / "conf" / "dpm.toml"


def test_DPM_CONFIG가_빈_값이면_기본_경로를_쓴다() -> None:
    assert resolve_config_path({CONFIG_ENV_VAR: "  "}) == default_config_path()


def test_경로를_주지_않으면_DPM_CONFIG_파일을_읽는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path, '[me]\nname = "환경변수로 찾음"\n', name="custom.toml")
    monkeypatch.setenv(CONFIG_ENV_VAR, str(path))

    assert load_settings().me.name == "환경변수로 찾음"


# ---------------------------------------------------------------- 내용 읽기


def test_ARCHITECTURE_6장_예시를_읽는다(tmp_path: Path) -> None:
    s = load_settings(write_config(tmp_path, ARCHITECTURE_EXAMPLE))

    assert s.me.name == "홍길동"
    assert s.me.emails == ["me@company.com", "me.alias@company.com"]
    assert s.server.port == 8765
    assert s.paths.data_dir is None
    assert s.paths.backup_dir is None
    [account] = s.mail.accounts
    assert account.name == "회사"
    assert account.kind == "imap"
    assert account.host == "imap.example.com"
    assert account.folders.inbox == "INBOX"
    assert account.folders.sent == "auto"
    assert account.interval_min == 10
    assert s.ai.provider == "anthropic"
    assert s.ai.model_fast == "claude-haiku-4-5"
    assert s.ai.daily_budget_usd == 1.0
    assert s.calendar.enabled is False
    assert s.notify.slack.enabled is False


def test_저장소의_config_example_toml은_유효하다() -> None:
    s = load_settings(REPO_ROOT / "config.example.toml")

    assert s.mail.accounts[0].name == "회사"
    assert s.mail.accounts[0].initial_days == 30
    assert s.ai.send_body is False


def test_메일_본문은_기본으로_AI_에_보내지_않고_첫_수집은_30일(tmp_path: Path) -> None:
    """ADR 0008: 적지 않으면 본문 전송 꺼짐, 첫 수집 30일."""
    s = load_settings(write_config(tmp_path, '[[mail.accounts]]\nname = "회사"\nhost = "h"\n'))

    assert s.ai.send_body is False
    assert s.mail.accounts[0].initial_days == 30


def test_eml_폴더_계정(tmp_path: Path) -> None:
    """ADR 0009: Windows 경로는 작은따옴표(TOML 리터럴 문자열)로 적으면 그대로."""
    text = '[[mail.accounts]]\nname = "회사"\nkind = "eml_dir"\npath = \'D:\\MailBackup\'\n'

    [account] = load_settings(write_config(tmp_path, text)).mail.accounts

    assert (account.kind, account.path, account.host) == ("eml_dir", Path("D:\\MailBackup"), "")
    assert (account.folders.inbox, account.folders.sent) == ("INBOX", "auto")


def test_빈_파일이면_모두_기본값이다(tmp_path: Path) -> None:
    s = load_settings(write_config(tmp_path, ""))

    assert s.server.port == 8790
    assert s.mail.accounts == []
    assert s.ai.enabled is True
    assert s.data_dir == user_data_path("dpm", appauthor=False)
    assert s.backup_dir == s.data_dir / "backups"


def test_서버_주소는_항상_127_0_0_1이다(tmp_path: Path) -> None:
    s = load_settings(write_config(tmp_path, ""))

    assert s.server_host == SERVER_HOST == "127.0.0.1"


def test_경로를_지정하면_그_경로를_쓴다(tmp_path: Path) -> None:
    data = tmp_path / "data"
    text = f"[paths]\ndata_dir = '{data}'\n"

    s = load_settings(write_config(tmp_path, text))

    assert s.data_dir == data
    assert s.backup_dir == data / "backups"


def test_BOM이_붙은_UTF8_파일도_읽는다(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes('[me]\nname = "홍길동"\n'.encode("utf-8-sig"))

    assert load_settings(path).me.name == "홍길동"


# ---------------------------------------------------------------- 환경변수 우선


def test_환경변수가_파일보다_우선하고_나머지_값은_유지된다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_config(tmp_path, '[server]\nport = 8765\n[ai]\nprovider = "claude_cli"\n')
    monkeypatch.setenv("DPM_SERVER__PORT", "9000")
    monkeypatch.setenv("DPM_AI__ENABLED", "false")

    s = load_settings(path)

    assert s.server.port == 9000
    assert s.ai.enabled is False
    assert s.ai.provider == "claude_cli"


# ---------------------------------------------------------------- 오류


def test_파일이_없으면_ConfigNotFoundError(tmp_path: Path) -> None:
    with pytest.raises(ConfigNotFoundError, match="dpm init"):
        load_settings(tmp_path / "없음.toml")


def test_TOML_문법_오류는_ConfigError(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="읽을 수 없습니다"):
        load_settings(write_config(tmp_path, "[me\nname = "))


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        pytest.param('[server]\nhost = "0.0.0.0"\n', "host", id="서버_주소는_설정_불가"),
        pytest.param('[ai]\napi_key = "sk-..."\n', "api_key", id="비밀값_키는_거부"),
        pytest.param("[sever]\nport = 1\n", "sever", id="섹션_오타"),
        pytest.param("[server]\nport = 80\n", "port", id="포트_범위"),
        pytest.param('[ai]\nprovider = "openai"\n', "provider", id="AI_공급자_목록_외"),
        pytest.param("[ai]\ndaily_budget_usd = -1\n", "daily_budget_usd", id="음수_예산"),
        pytest.param(
            '[[mail.accounts]]\nname = "회사"\nhost = "a"\n'
            '[[mail.accounts]]\nname = "회사"\nhost = "b"\n',
            "중복",
            id="메일_계정_이름_중복",
        ),
        pytest.param(
            '[[mail.accounts]]\nname = "회사"\nkind = "imap"\n', "host", id="imap_host_누락"
        ),
        pytest.param(
            '[[mail.accounts]]\nname = "회사"\nhost = "a"\ninterval_min = 0\n',
            "interval_min",
            id="수집_주기_0",
        ),
        pytest.param(
            '[[mail.accounts]]\nname = "회사"\nkind = "eml_dir"\n', "path", id="eml_dir_path_누락"
        ),
        pytest.param(
            '[[mail.accounts]]\nname = "회사"\nhost = "a"\ninitial_days = 400\n',
            "initial_days",
            id="첫_수집_기간_1년_초과",
        ),
    ],
)
def test_잘못된_내용은_ConfigError(tmp_path: Path, text: str, hint: str) -> None:
    with pytest.raises(ConfigError, match=hint) as info:
        load_settings(write_config(tmp_path, text))

    assert "config.toml" in str(info.value)
