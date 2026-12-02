"""Entry point of the ``distillery`` command (ADR-0022)."""

from typing import Annotated

import typer

from distillery.core import __version__

app = typer.Typer(
    name="distillery",
    help="Distil open-weight teachers into Qwen students on a budget.",
    no_args_is_help=True,
)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"distillery {__version__}")
        raise typer.Exit


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Distil open-weight teachers into Qwen students on a budget."""


def main() -> None:
    app()
