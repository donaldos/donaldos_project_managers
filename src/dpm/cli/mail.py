"""`dpm mail fetch`·`dpm mail classify` — 서버 없이 메일을 한 번 수집·분류한다.

서버가 떠 있으면 주기 작업이 수집하고 바로 분류한다.
"""

from __future__ import annotations

from typing import Annotated

import typer

from dpm.cli._common import EXIT_ERROR, app, fail, services
from dpm.core.errors import DpmError

mail_app = typer.Typer(help="메일 수집·분류", no_args_is_help=True)
app.add_typer(mail_app, name="mail")


@mail_app.command("fetch")
def fetch(
    ctx: typer.Context,
    account: Annotated[
        str | None, typer.Option("--account", "-a", help="이 계정만 (기본: 전부)")
    ] = None,
) -> None:
    """설정의 메일 계정에서 새 메일을 가져오고 규칙으로 분류한다. 메일함·폴더는 읽기만 한다."""
    try:
        svc = services(ctx).mail_ingest()
        if not svc.accounts():
            fail(
                "수집할 메일 계정이 없습니다. 설정 파일에 [[mail.accounts]] "
                '(kind = "eml_dir" 또는 "imap") 추가'
            )
        typer.echo("메일 수집 중… (처음에는 오래 걸릴 수 있습니다)")
        reports = svc.run(account)
        for report in reports:
            typer.echo(report.summary(), err=not report.ok)
        typer.echo(services(ctx).mail_classify().run().summary())
    except DpmError as exc:
        fail(exc)
    if not all(r.ok for r in reports):
        raise typer.Exit(EXIT_ERROR)


@mail_app.command("classify")
def classify(
    ctx: typer.Context,
    everything: Annotated[
        bool, typer.Option("--all", help="분류 결과를 모두 지우고 처음부터 다시")
    ] = False,
) -> None:
    """저장된 메일을 프로젝트 규칙으로 분류한다 (기본: 규칙·메일이 바뀐 스레드만)."""
    try:
        report = services(ctx).mail_classify().run(everything=everything)
    except DpmError as exc:
        fail(exc)
    typer.echo(report.summary())
