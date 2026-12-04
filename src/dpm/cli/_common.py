"""CLI 공통: Typer 앱, 서비스 주입 Protocol, 오류 처리."""

from __future__ import annotations

from typing import Annotated, NoReturn, Protocol

import typer

from dpm import __version__
from dpm.core.errors import DpmError
from dpm.services.doctor import DoctorService
from dpm.services.mail_classify import MailClassifyService
from dpm.services.mail_ingest import MailIngestService
from dpm.services.maintenance import MaintenanceService
from dpm.services.secrets import SecretService
from dpm.services.transfer import TransferService

EXIT_NOT_FOUND = 1
EXIT_ERROR = 2


class AppServices(Protocol):
    """CLI 가 쓰는 서비스 모음 (bootstrap.Container). 필요할 때 처음 만든다(lazy)."""

    def secrets(self) -> SecretService: ...

    def doctor(self) -> DoctorService: ...

    def maintenance(self) -> MaintenanceService: ...

    def transfer(self) -> TransferService: ...

    def mail_ingest(self) -> MailIngestService: ...

    def mail_classify(self) -> MailClassifyService: ...

    def server_running(self) -> bool: ...

    def serve(self, *, port: int | None, reload: bool) -> None: ...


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


def services(ctx: typer.Context) -> AppServices:
    if ctx.obj is None:
        raise RuntimeError(
            "AppServices 가 주입되지 않았습니다. dpm.bootstrap.main 으로 실행하세요."
        )
    found: AppServices = ctx.obj
    return found


def fail(exc: DpmError | str) -> NoReturn:
    typer.echo(f"오류: {exc}", err=True)
    raise typer.Exit(EXIT_ERROR)
