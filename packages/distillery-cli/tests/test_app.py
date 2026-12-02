from typer.testing import CliRunner

from distillery.cli.app import app
from distillery.core import __version__

runner = CliRunner()


def test_version_flag_prints_core_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"distillery {__version__}"


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Usage" in result.output
