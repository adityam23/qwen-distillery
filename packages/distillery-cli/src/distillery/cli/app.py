"""Entry point of the ``distillery`` command (ADR-0022).

Commands parse arguments, call the core run service and print. Errors a user can fix are
printed as one message with exit code 1.
"""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast

import typer

from distillery.cli.render import plan_table, status_table
from distillery.cli.selftest import run_local, selftest_graph
from distillery.cli.wiring import Services, ServicesFactory, from_config
from distillery.core import __version__
from distillery.core.api.ids import RunId
from distillery.core.api.stage import StageStatus
from distillery.core.config import ConfigError, load_graph
from distillery.core.planner import PlanningError
from distillery.core.plugins import UnknownPluginError
from distillery.core.run import NothingToResumeError
from distillery.core.run.plan import Plan, StageGraph
from distillery.core.run.repository import RunNotFoundError
from distillery.core.service import AnotherRunActiveError, RunView

app = typer.Typer(
    name="distillery",
    help="Distil open-weight teachers into Qwen students on a budget.",
    no_args_is_help=True,
)

_USER_ERRORS = (
    ConfigError,
    UnknownPluginError,
    PlanningError,
    RunNotFoundError,
    AnotherRunActiveError,
    NothingToResumeError,
)

RunFile = Annotated[Path, typer.Argument(help="Run file listing the stages.", show_default=False)]
RunIdArg = Annotated[
    str | None, typer.Argument(help="Defaults to the active run.", show_default=False)
]
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")]


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"distillery {__version__}")
        raise typer.Exit


@app.callback()
def root(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(help="User config file. Defaults to ~/.config/distillery/config.yaml."),
    ] = None,
    version: Annotated[  # noqa: ARG001 - handled by its eager callback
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
    if ctx.obj is None:
        ctx.obj = from_config(config)


@app.command()
def plan(ctx: typer.Context, run_file: RunFile) -> None:
    """Price a run with live offers, without starting it."""
    with _user_errors():
        services = _services(ctx)
        typer.echo(plan_table(_plan(services, load_graph(run_file))))


@app.command()
def run(ctx: typer.Context, run_file: RunFile, yes: Yes = False) -> None:
    """Plan a run, confirm its cost and start it. The watcher does the rest."""
    with _user_errors():
        services = _services(ctx)
        _start(services, _plan(services, load_graph(run_file)), yes=yes)


@app.command()
def status(ctx: typer.Context, run_id: RunIdArg = None) -> None:
    """Show the stages of a run."""
    with _user_errors():
        services = _services(ctx)
        typer.echo(status_table(services.runs.view(_run_id(services, run_id))))


@app.command()
def stop(ctx: typer.Context, run_id: RunIdArg = None) -> None:
    """Stop a run: running stages save a checkpoint and exit, nothing new starts."""
    with _user_errors():
        services = _services(ctx)
        target = _run_id(services, run_id)
        services.runs.stop(target)
        typer.echo(f"asked run {target} to stop; `distillery resume` continues it")


@app.command()
def resume(ctx: typer.Context, run_id: RunIdArg = None) -> None:
    """Continue a stopped, stalled or preempted run from its latest checkpoints."""
    with _user_errors():
        services = _services(ctx)
        target = _run_id(services, run_id, include_settled=True)
        services.runs.resume(target)
        typer.echo(f"resumed run {target}")


@app.command()
def gc(ctx: typer.Context) -> None:
    """Terminate nodes that no live attempt owns."""
    with _user_errors():
        terminated = _services(ctx).runs.gc()
        typer.echo(f"terminated {len(terminated)} orphaned node(s)")
        for node in terminated:
            typer.echo(f"  {node.node_id} ({node.tags.run_id}/{node.tags.stage})")


@app.command()
def selftest(
    ctx: typer.Context,
    local: Annotated[
        bool,
        typer.Option(
            "--local",
            help="Run in this process on fakes, with one node lost mid-stage. Needs no config.",
        ),
    ] = False,
    step_seconds: Annotated[
        float | None,
        typer.Option(
            min=0,
            help="How long each noop step takes, in seconds. Defaults to 3, or 0.05 with --local.",
            show_default=False,
        ),
    ] = None,
    yes: Yes = False,
) -> None:
    """Run a two-stage noop pipeline to check the setup end to end."""
    with _user_errors():
        if local:
            view = run_local(
                lose_node=True,
                step_seconds=0.05 if step_seconds is None else step_seconds,
                on_change=_echo_change,
            )
        else:
            services = _services(ctx)
            started = _start(
                services,
                _plan(
                    services,
                    selftest_graph(step_seconds=3.0 if step_seconds is None else step_seconds),
                ),
                yes=yes,
            )
            typer.echo("waiting for the watcher; Ctrl-C leaves the run going")
            view = services.runs.wait(
                started.run_id, poll=services.poll_interval, on_change=_echo_change
            )
            gc(ctx)
        typer.echo(status_table(view))
        if any(s.status is not StageStatus.SUCCEEDED for s in view.state.stages.values()):
            typer.echo("selftest failed", err=True)
            raise typer.Exit(1)
        typer.echo("selftest passed")


def _services(ctx: typer.Context) -> Services:
    return cast(ServicesFactory, ctx.obj)()


def _plan(services: Services, graph: StageGraph) -> Plan:
    return services.runs.plan(graph, image=services.image())


def _start(services: Services, plan: Plan, *, yes: bool) -> Plan:
    typer.echo(plan_table(plan))
    if not yes:
        typer.confirm("Start this run?", abort=True)
    services.runs.start(plan)
    typer.echo(f"started run {plan.run_id}")
    return plan


def _run_id(services: Services, given: str | None, *, include_settled: bool = False) -> RunId:
    if given is not None:
        return RunId(given)
    active = services.runs.active_run()
    if active is None:
        hint = "; pass its id" if include_settled else ""
        raise RunNotFoundError(f"no run is active{hint}")
    return active


def _echo_change(view: RunView) -> None:
    stages = ", ".join(f"{name} {s.status.value}" for name, s in view.state.stages.items())
    typer.echo(f"  {stages}")


@contextmanager
def _user_errors() -> Generator[None]:
    try:
        yield
    except _USER_ERRORS as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(1) from None


def main() -> None:
    app()
