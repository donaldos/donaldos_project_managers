"""`dpm init` 이 쓰는 설정 파일 생성기."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from dpm.core.config import load_settings
from dpm.core.config_writer import (
    InitAnswers,
    MailAccountAnswers,
    parse_emails,
    render_config,
    toml_str,
    validate_config_text,
    write_config,
)
from dpm.core.errors import ConfigError


@pytest.mark.parametrize(
    "value",
    ["홍길동", 'say "hi"', r"C:\Users\홍길동\dpm", "줄\n바꿈\t탭", "제어\x01문자\x7f", ""],
)
def test_toml_str는_원래_값으로_다시_읽힌다(value: str) -> None:
    assert tomllib.loads(f"v = {toml_str(value)}")["v"] == value


def test_parse_emails는_공백_빈칸_중복을_정리한다() -> None:
    assert parse_emails(" a@x.com, ,b@x.com; a@x.com ") == ["a@x.com", "b@x.com"]
    assert parse_emails("") == []


def test_최소_답변으로_유효한_설정을_만든다() -> None:
    s = validate_config_text(render_config(InitAnswers(name="홍길동")))

    assert s.me.name == "홍길동"
    assert s.me.emails == []
    assert s.server.port == 8790
    assert s.ai.enabled is False
    assert s.ai.provider == "none"
    assert s.mail.accounts == []


def test_메일_계정과_AI_설정을_포함한다() -> None:
    answers = InitAnswers(
        name='홍 "길동"',
        emails=["me@company.com", "alias@company.com"],
        port=9001,
        ai_provider="anthropic",
        mail_account=MailAccountAnswers(
            name="회사", host="imap.company.com", user="me@company.com"
        ),
    )

    s = validate_config_text(render_config(answers))

    assert s.me.name == '홍 "길동"'
    assert s.me.emails == ["me@company.com", "alias@company.com"]
    assert s.server.port == 9001
    assert (s.ai.enabled, s.ai.provider) == (True, "anthropic")
    assert s.ai.send_body is False  # ADR 0008
    [account] = s.mail.accounts
    assert account.initial_days == 30
    assert (account.name, account.host, account.user) == (
        "회사",
        "imap.company.com",
        "me@company.com",
    )


def test_eml_폴더_계정_Windows_경로() -> None:
    account = MailAccountAnswers(name="회사", kind="eml_dir", path="D:\\MailBackup")

    s = validate_config_text(render_config(InitAnswers(name="a", mail_account=account)))

    [acc] = s.mail.accounts
    assert (acc.kind, str(acc.path), acc.host) == ("eml_dir", "D:\\MailBackup", "")


def test_만든_파일에는_비밀값_항목이_없다() -> None:
    text = render_config(
        InitAnswers(name="a", mail_account=MailAccountAnswers(name="회사", host="h", user="u"))
    )

    assert "password" not in text
    assert "api_key" not in text


# ---------------------------------------------------------------- 저장


def test_새_파일을_저장한다(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "config.toml"

    backup = write_config(path, render_config(InitAnswers(name="홍길동")))

    assert backup is None
    assert load_settings(path).me.name == "홍길동"
    assert not path.with_name("config.toml.tmp").exists()


def test_이미_있으면_덮어쓰지_않는다(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("# 원래 내용", encoding="utf-8")

    with pytest.raises(ConfigError, match="이미 있습니다"):
        write_config(path, render_config(InitAnswers(name="새")))

    assert path.read_text(encoding="utf-8") == "# 원래 내용"


def test_덮어쓰면_기존_파일을_bak으로_남긴다(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("# 1", encoding="utf-8")
    (tmp_path / "config.toml.bak").write_text("# 0", encoding="utf-8")

    backup = write_config(path, render_config(InitAnswers(name="새")), overwrite=True)

    assert backup == tmp_path / "config.toml.bak2"
    assert backup.read_text(encoding="utf-8") == "# 1"
    assert (tmp_path / "config.toml.bak").read_text(encoding="utf-8") == "# 0"
    assert load_settings(path).me.name == "새"


def test_잘못된_답변이면_파일을_만들지_않는다(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"

    with pytest.raises(ConfigError, match="올바르지 않습니다"):
        write_config(path, render_config(InitAnswers(name="a", port=80)))

    assert not path.exists()
