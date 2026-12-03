"""`dpm serve / doctor / migrate / backup / restore`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from dpm.cli._common import EXIT_NOT_FOUND, app, fail, services
from dpm.core.errors import DpmError
from dpm.domain.health import CheckStatus, overall
from dpm.domain.maintenance import MigrationReport

_LABELS = {
    CheckStatus.OK: ("정상", typer.colors.GREEN),
    CheckStatus.WARN: ("경고", typer.colors.YELLOW),
    CheckStatus.FAIL: ("실패", typer.colors.RED),
}


@app.command("serve")
def serve(
    ctx: typer.Context,
    port: Annotated[int | None, typer.Option(help="포트 (기본: 설정 파일 값)")] = None,
    reload: Annotated[
        bool, typer.Option("--reload", help="코드가 바뀌면 다시 시작 (개발용)")
    ] = False,
) -> None:
    """웹 서버를 실행한다 (127.0.0.1 에서만)."""
    try:
        services(ctx).serve(port=port, reload=reload)
    except DpmError as exc:
        fail(exc)


@app.command("doctor")
def doctor(ctx: typer.Context) -> None:
    """설정·데이터 폴더·DB·keyring·비밀값 상태를 점검한다. 실패가 있으면 종료 코드 1."""
    results = services(ctx).doctor().run()
    width = max(len(r.name) for r in results)
    for r in results:
        label, color = _LABELS[r.status]
        typer.echo(f"[{typer.style(label, fg=color)}] {r.name.ljust(width)}  {r.detail}")
        if r.hint and r.status is not CheckStatus.OK:
            typer.echo(f"       {' ' * width}  → {r.hint}")

    counts = {s: sum(r.status is s for r in results) for s in CheckStatus}
    typer.echo(
        f"\n결과: 정상 {counts[CheckStatus.OK]} · 경고 {counts[CheckStatus.WARN]} "
        f"· 실패 {counts[CheckStatus.FAIL]}"
    )
    if overall(results) is CheckStatus.FAIL:
        raise typer.Exit(EXIT_NOT_FOUND)


@app.command("migrate")
def migrate(ctx: typer.Context) -> None:
    """DB 를 최신 스키마로 올린다 (바꾸기 전에 자동 스냅샷)."""
    try:
        svc = services(ctx).maintenance()
        typer.echo(f"DB: {svc.db_path}")
        _print_migration(svc.migrate())
    except DpmError as exc:
        fail(exc)


@app.command("backup")
def backup(
    ctx: typer.Context,
    dest: Annotated[
        Path | None, typer.Option(help="저장할 폴더 (기본: 설정의 backup_dir)", file_okay=False)
    ] = None,
) -> None:
    """DB 백업 파일을 만든다 (무결성 검사 포함)."""
    try:
        report = services(ctx).maintenance().backup(dest)
    except DpmError as exc:
        fail(exc)
    typer.echo(f"백업함: {report.path} ({report.size_bytes:,} bytes)")


@app.command("restore")
def restore(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="복원할 백업 파일 (.db)", dir_okay=False)],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="확인 질문 없이 진행")] = False,
) -> None:
    """백업 파일로 DB 를 되돌린다. 현재 DB 는 먼저 pre-restore 사본으로 남긴다."""
    svc = services(ctx)
    if svc.server_running():
        fail("dpm 서버가 실행 중입니다. 서버를 종료한 뒤 복원하세요.")
    try:
        maintenance = svc.maintenance()
        revision = maintenance.inspect_backup(source)
        typer.echo(f"백업 파일: {source} (스키마 {revision})")
        typer.echo(f"대상 DB:   {maintenance.db_path}")
        if not yes and not typer.confirm("현재 DB 를 이 백업으로 바꿀까요?", default=False):
            typer.echo("취소함")
            raise typer.Exit(EXIT_NOT_FOUND)
        report = maintenance.restore(source)
    except DpmError as exc:
        fail(exc)
    if report.safety_snapshot is not None:
        typer.echo(f"복원 전 DB 사본: {report.safety_snapshot}")
    _print_migration(report.migration)
    typer.echo("복원함")


def _print_migration(report: MigrationReport) -> None:
    if not report.changed:
        typer.echo(f"스키마: {report.to_revision} (이미 최신)")
        return
    typer.echo(f"스키마: {report.from_revision or '없음'} → {report.to_revision}")
    if report.snapshot is not None:
        typer.echo(f"마이그레이션 전 스냅샷: {report.snapshot}")
