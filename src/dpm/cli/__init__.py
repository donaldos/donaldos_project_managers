"""`dpm` 명령줄 (Typer).

서비스는 직접 만들지 않고 `ctx.obj`(AppServices)로 받는다.
실제 조립은 `dpm.bootstrap.main` 이 한다 (ADR 0005).
"""

from dpm.cli import admin, mail, secret, setup, transfer  # noqa: F401  — 명령 등록
from dpm.cli._common import EXIT_ERROR, EXIT_NOT_FOUND, AppServices, app

__all__ = ["EXIT_ERROR", "EXIT_NOT_FOUND", "AppServices", "app"]
