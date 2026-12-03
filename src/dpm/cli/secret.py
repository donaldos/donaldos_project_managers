"""`dpm secret set/get/delete`."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from dpm.cli._common import EXIT_NOT_FOUND, app, fail, services
from dpm.core.errors import DpmError

secret_app = typer.Typer(
    help="비밀값(비밀번호·API 키) 관리 — OS keyring 에 저장",
    no_args_is_help=True,
)
app.add_typer(secret_app, name="secret")

NameArg = Annotated[str, typer.Argument(help="비밀값 이름 (예: imap, anthropic, mail:회사)")]


@secret_app.command("set")
def secret_set(
    ctx: typer.Context,
    name: NameArg,
    from_stdin: Annotated[
        bool, typer.Option("--stdin", help="값을 표준입력 첫 줄에서 읽음 (스크립트용)")
    ] = False,
) -> None:
    """비밀값을 저장한다. 값은 화면에 보이지 않게 입력받는다."""
    if from_stdin:
        value = sys.stdin.readline().rstrip("\r\n")
    else:
        value = typer.prompt("값", hide_input=True, confirmation_prompt="값 확인")
    try:
        services(ctx).secrets().set(name, value)
    except DpmError as exc:
        fail(exc)
    typer.echo(f"저장함: {name}")


@secret_app.command("get")
def secret_get(ctx: typer.Context, name: NameArg) -> None:
    """비밀값이 있는지만 알려준다 (값은 출력하지 않음). 없으면 종료 코드 1."""
    try:
        found = services(ctx).secrets().exists(name)
    except DpmError as exc:
        fail(exc)
    if not found:
        typer.echo(f"없음: {name}")
        raise typer.Exit(EXIT_NOT_FOUND)
    typer.echo(f"있음: {name}")


@secret_app.command("delete")
def secret_delete(ctx: typer.Context, name: NameArg) -> None:
    """비밀값을 지운다. 원래 없었으면 종료 코드 1."""
    try:
        deleted = services(ctx).secrets().delete(name)
    except DpmError as exc:
        fail(exc)
    if not deleted:
        typer.echo(f"없음: {name}")
        raise typer.Exit(EXIT_NOT_FOUND)
    typer.echo(f"삭제함: {name}")
