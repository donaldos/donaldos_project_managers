"""`dpm` 명령줄 진입점 (Typer)."""

from typing import Annotated

import typer

from dpm import __version__

app = typer.Typer(
    name="dpm",
    help="개인용 업무 프로젝트 관리 도구",
    no_args_is_help=True,
    add_completion=False,
)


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
