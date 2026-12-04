"""`dpm export / import` — 프로젝트·담당자를 파일로 내보내고 다시 가져온다 (ADR 0007)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from dpm.cli._common import EXIT_NOT_FOUND, app, fail, services
from dpm.core.errors import DpmError
from dpm.domain.errors import InvalidInputError
from dpm.domain.transfer import ImportReport
from dpm.services.transfer import EXPORT_KINDS, ExportKind

ERRORS_SHOWN = 30


@app.command("export")
def export(
    ctx: typer.Context,
    kind: Annotated[
        str, typer.Option("--format", "-f", help="json(전체) | contacts.csv | projects.csv")
    ] = "json",
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="저장할 파일 또는 폴더 (기본: 현재 폴더)")
    ] = None,
) -> None:
    """조직·담당자·프로젝트(멤버·특성)·내 프로필을 파일로 내보낸다."""
    matched = [k for k in EXPORT_KINDS if k == kind]
    if not matched:
        fail(f"--format 은 {', '.join(EXPORT_KINDS)} 중 하나여야 합니다")
    chosen: ExportKind = matched[0]
    try:
        svc = services(ctx).transfer()
        target = out or Path.cwd()
        if target.is_dir():
            target = target / svc.export_filename(chosen)
        target.write_text(svc.export(chosen), encoding="utf-8", newline="")
    except (DpmError, OSError) as exc:
        fail(str(exc))
    typer.echo(f"내보냄: {target}")


@app.command("import")
def import_(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="내보낸 파일 (.json 또는 .csv)", dir_okay=False)],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="확인 질문 없이 진행")] = False,
) -> None:
    """내보낸 파일을 가져온다. 이미 있는 항목은 건드리지 않고 새 항목만 추가한다."""
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        fail(f"파일을 읽을 수 없습니다: {exc}")
    try:
        svc = services(ctx).transfer()
        report = svc.preview(text)
        print_report(report)
        if not report.ok:
            fail("오류가 있어 가져오지 않았습니다. 파일을 고친 뒤 다시 시도하세요.")
        if report.created == 0:
            typer.echo("새로 추가할 항목이 없습니다.")
            return
        if not yes and not typer.confirm(f"{report.created}개 항목을 추가할까요?", default=False):
            typer.echo("취소함")
            raise typer.Exit(EXIT_NOT_FOUND)
        report = svc.apply(text)
    except InvalidInputError as exc:
        fail(" / ".join(exc.errors.values()))
    except DpmError as exc:
        fail(exc)
    if not report.applied:
        fail("가져오는 중 오류가 생겨 저장하지 않았습니다.")
    typer.echo(f"가져옴: {report.created}개 추가")


def print_report(report: ImportReport) -> None:
    typer.echo(f"파일 형식: {report.source}")
    for entity, (added, same) in report.summary().items():
        typer.echo(f"  {entity}: 추가 {added} · 이미 있음 {same}")
    for line in report.lines:
        if line.detail:
            typer.echo(f"    - {line.entity} {line.name}: {line.outcome.label} ({line.detail})")
    if report.errors:
        typer.echo(f"오류 {len(report.errors)}건:", err=True)
        for error in report.errors[:ERRORS_SHOWN]:
            typer.echo(f"  - {error}", err=True)
        if len(report.errors) > ERRORS_SHOWN:
            typer.echo(f"  … 외 {len(report.errors) - ERRORS_SHOWN}건", err=True)
