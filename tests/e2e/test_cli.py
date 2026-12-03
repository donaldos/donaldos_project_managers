"""`dpm` CLI 진입점 테스트."""

from typer.testing import CliRunner

from dpm import __version__
from dpm.cli import app

runner = CliRunner()


def test_version_옵션은_버전을_출력한다() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.strip() == f"dpm {__version__}"


def test_설치된_패키지_메타데이터에서_버전을_읽는다() -> None:
    assert "unknown" not in __version__
