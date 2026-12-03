"""`dpm` 명령줄 (Typer).

서비스는 직접 만들지 않고 `ctx.obj`(AppServices)로 받는다.
실제 조립은 `dpm.bootstrap.main` 이 한다 (ADR 0005).
"""

from __future__ import annotations

import sys
from typing import Annotated, NoReturn, Protocol

import typer

from dpm import __version__
from dpm.core.errors import DpmError
from dpm.services.secrets import SecretService

EXIT_NOT_FOUND = 1
EXIT_ERROR = 2


class AppServices(Protocol):
    """CLI 가 쓰는 서비스 모음. 필요할 때 처음 만든다(lazy)."""

    def secrets(self) -> SecretService: ...


app = typer.Typer(
    name="dpm",
    help="개인용 업무 프로젝트 관리 도구",
    no_args_is_help=True,
    add_completion=False,
)
secret_app = typer.Typer(
    help="비밀값(비밀번호·API 키) 관리 — OS keyring 에 저장",
    no_args_is_help=True,
)
app.add_typer(secret_app, name="secret")


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"dpm {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="버전을 출력하고 종료",
            callback=_print_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """개인용 업무 프로젝트 관리 도구."""


def _services(ctx: typer.Context) -> AppServices:
    if ctx.obj is None:
        raise RuntimeError(
            "AppServices 가 주입되지 않았습니다. dpm.bootstrap.main 으로 실행하세요."
        )
    services: AppServices = ctx.obj
    return services


def _fail(exc: DpmError) -> NoReturn:
    typer.echo(f"오류: {exc}", err=True)
    raise typer.Exit(EXIT_ERROR)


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
        _services(ctx).secrets().set(name, value)
    except DpmError as exc:
        _fail(exc)
    typer.echo(f"저장함: {name}")


@secret_app.command("get")
def secret_get(ctx: typer.Context, name: NameArg) -> None:
    """비밀값이 있는지만 알려준다 (값은 출력하지 않음). 없으면 종료 코드 1."""
    try:
        found = _services(ctx).secrets().exists(name)
    except DpmError as exc:
        _fail(exc)
    if not found:
        typer.echo(f"없음: {name}")
        raise typer.Exit(EXIT_NOT_FOUND)
    typer.echo(f"있음: {name}")


@secret_app.command("delete")
def secret_delete(ctx: typer.Context, name: NameArg) -> None:
    """비밀값을 지운다. 원래 없었으면 종료 코드 1."""
    try:
        deleted = _services(ctx).secrets().delete(name)
    except DpmError as exc:
        _fail(exc)
    if not deleted:
        typer.echo(f"없음: {name}")
        raise typer.Exit(EXIT_NOT_FOUND)
    typer.echo(f"삭제함: {name}")
