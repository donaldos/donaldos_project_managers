"""`dpm init` — 설정 파일 만들기 마법사."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, cast

import typer

from dpm.cli._common import EXIT_NOT_FOUND, app, fail
from dpm.core.config import CONFIG_ENV_VAR, DEFAULT_PORT, resolve_config_path
from dpm.core.config_writer import (
    AIProvider,
    InitAnswers,
    MailAccountAnswers,
    parse_emails,
    render_config,
    write_config,
)
from dpm.core.errors import ConfigError

AI_CHOICES = ("none", "anthropic", "claude_cli")
MAIL_CHOICES = ("none", "eml_dir", "imap")


@app.command("init")
def init(
    force: Annotated[
        bool, typer.Option("--force", help="이미 있으면 기존 파일을 .bak 으로 남기고 새로 만듦")
    ] = False,
) -> None:
    """설정 파일(config.toml)을 질문에 답해 만든다."""
    path = resolve_config_path()
    typer.echo(f"설정 파일 위치: {path}  (다른 위치: 환경변수 {CONFIG_ENV_VAR})")
    if path.exists() and not force:
        typer.echo("이미 설정 파일이 있습니다. 새로 만들려면 --force 를 붙이세요.")
        raise typer.Exit(EXIT_NOT_FOUND)

    answers = _ask()
    try:
        backup = write_config(path, render_config(answers), overwrite=force)
    except ConfigError as exc:
        fail(exc)

    typer.echo(f"\n저장함: {path}")
    if backup is not None:
        typer.echo(f"기존 파일은 {backup} 로 남겼습니다.")
    _print_next_steps(answers)


def _ask() -> InitAnswers:
    name = typer.prompt("내 이름")
    emails = parse_emails(
        typer.prompt("내 메일 주소 (별칭 포함, 쉼표로 구분)", default="", show_default=False)
    )
    port = typer.prompt("웹 서버 포트", default=DEFAULT_PORT, type=int)

    typer.echo("AI 요약 방식: none(사용 안 함) / anthropic(API 키 필요)")
    typer.echo("              claude_cli(설치된 Claude CLI 사용)")
    provider = _ask_choice("AI 사용 방식", AI_CHOICES, default="none")

    typer.echo("메일 가져오기: none(나중에) / eml_dir(.eml 파일이 쌓이는 폴더) / imap(메일 서버)")
    kind = _ask_choice("메일 가져오기 방식", MAIL_CHOICES, default="none")
    account: MailAccountAnswers | None = None
    if kind == "eml_dir":
        account = MailAccountAnswers(
            name=typer.prompt("계정 이름", default="회사"),
            kind="eml_dir",
            path=_ask_mail_folder(),
        )
    elif kind == "imap":
        account = MailAccountAnswers(
            name=typer.prompt("계정 이름", default="회사"),
            host=typer.prompt("IMAP 서버 주소 (예: imap.example.com)"),
            user=typer.prompt("로그인 아이디", default=emails[0] if emails else None),
        )
    return InitAnswers(
        name=name,
        emails=emails,
        port=port,
        ai_provider=cast(AIProvider, provider),
        mail_account=account,
    )


def _ask_mail_folder() -> str:
    """eml 루트 폴더. 없으면 알려 주되 그대로 쓸 수도 있다 (나중에 만들 폴더 등)."""
    while True:
        raw = str(typer.prompt("eml 폴더 (그 아래 Inbox·Sent 폴더가 있는 곳)")).strip().strip('"')
        if Path(raw).is_dir() or typer.confirm(f"  '{raw}' 폴더가 없습니다. 그대로 쓸까요?"):
            return raw


def _ask_choice(text: str, choices: tuple[str, ...], *, default: str) -> str:
    """목록에 있는 값이 나올 때까지 다시 묻는다."""
    while True:
        value = str(typer.prompt(text, default=default)).strip()
        if value in choices:
            return value
        typer.echo(f"  다음 중 하나를 입력하세요: {', '.join(choices)}")


def _print_next_steps(answers: InitAnswers) -> None:
    steps = []
    if answers.mail_account is not None and answers.mail_account.kind == "imap":
        steps.append(f"dpm secret set mail:{answers.mail_account.name}   # 메일 비밀번호")
    if answers.ai_provider == "anthropic":
        steps.append("dpm secret set anthropic   # Anthropic API 키")
    steps += ["dpm doctor                 # 점검", "dpm serve                  # 웹 화면 실행"]
    typer.echo("\n다음 단계:")
    for step in steps:
        typer.echo(f"  {step}")
