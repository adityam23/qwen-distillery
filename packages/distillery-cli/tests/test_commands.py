import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from distillery.cli.app import app
from distillery.cli.wiring import Services
from distillery.core.api import RunId, StageName
from distillery.core.run import RunRepository
from distillery.core.service import RunService
from distillery.core.testing import (
    ONE_GPU,
    FakeBackend,
    InMemoryStore,
    InProcessSite,
    gpu_offer,
    no_node_images,
    node_images,
    node_launch,
)
from distillery.core.watch import RunWatcher

type Invoke = Callable[..., Result]

RUN_FILE = """
stages:
  - {name: first, kind: noop, params: {steps: 600, step_seconds: 6}, resources: {gpu_count: 1}}
  - {name: second, kind: noop, needs: [first], resources: {gpu_count: 1}}
"""


@pytest.fixture
def run_file(tmp_path: Path) -> Path:
    path = tmp_path / "run.yaml"
    path.write_text(RUN_FILE)
    return path


def _started_run(invoke: Invoke, run_file: Path) -> str:
    result = invoke("run", "--yes", str(run_file))
    assert result.exit_code == 0, result.output
    return result.output.split("started run ")[1].split()[0]


def test_plan_prints_prices_and_total(invoke: Invoke, run_file: Path) -> None:
    """The first stage's 600 steps of 6 s plus 5 min boot is 1h05m at $0.20 an hour, capped
    10% higher; the second costs only its 5 min boot."""
    result = invoke("plan", str(run_file))
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].startswith("run ")
    assert lines[0].endswith("image img@sha256:1 for first, second")
    assert lines[1].split() == [
        "stage",
        "node",
        "$/h",
        "cap",
        "$/h",
        "est.",
        "time",
        "est.",
        "cost",
    ]
    assert lines[2].split() == [
        "first",
        "1x",
        "FAKE",
        "on-demand",
        "$0.20",
        "$0.22",
        "1h05m",
        "$0.22",
    ]
    assert lines[3].split()[0] == "second"
    assert lines[4].split() == ["total", "$0.23"]


def test_plan_needs_a_node_image(services: Services, run_file: Path) -> None:
    result = CliRunner().invoke(
        app, ["plan", str(run_file)], obj=lambda: replace(services, images=no_node_images)
    )
    assert result.exit_code == 1
    assert "set node.image or node.images.noop" in result.output


def test_missing_config_is_reported(tmp_path: Path, run_file: Path) -> None:
    result = CliRunner().invoke(
        app, ["--config", str(tmp_path / "none.yaml"), "plan", str(run_file)]
    )
    assert result.exit_code == 1
    assert "error: cannot read" in result.output


def test_run_starts_after_confirmation_and_blocks_a_second_run(
    invoke: Invoke, run_file: Path
) -> None:
    declined = invoke("run", str(run_file), stdin="n\n")
    assert declined.exit_code == 1
    assert "Aborted" in declined.output
    assert "no run is active" in invoke("status").output

    run_id = _started_run(invoke, run_file)
    status = invoke("status")
    assert status.exit_code == 0
    assert status.output.splitlines()[0] == f"run {run_id} (active)"
    assert status.output.splitlines()[2].split() == ["first", "pending", "0"]
    assert status.output.splitlines()[-1] == "spent $0.00 on ended attempts"

    second = invoke("run", "--yes", str(run_file))
    assert second.exit_code == 1
    assert f"run {run_id} is still active" in second.output


def test_stop_and_resume(invoke: Invoke, run_file: Path) -> None:
    run_id = _started_run(invoke, run_file)
    assert invoke("resume").exit_code == 0
    assert f"asked run {run_id} to stop" in invoke("stop").output
    assert "stop requested" in invoke("status", run_id).output
    assert invoke("resume").output.strip() == f"resumed run {run_id}"
    assert "stop requested" not in invoke("status").output


def test_status_tells_why_a_stage_is_in_its_status(
    invoke: Invoke, run_file: Path, store: InMemoryStore
) -> None:
    run_id = _started_run(invoke, run_file)
    RunRepository(store, RunId(run_id)).update(
        lambda state: state.stall(StageName("first"), reason="no node\nanywhere")
    )
    assert "\n\nfirst: no node\n  anywhere\nspent " in invoke("status").output


def test_resume_without_an_active_run_needs_an_id(invoke: Invoke) -> None:
    result = invoke("resume")
    assert result.exit_code == 1
    assert "no run is active; pass a run id" in result.output


def test_unknown_run_is_reported(invoke: Invoke) -> None:
    result = invoke("status", "nope")
    assert result.exit_code == 1
    assert result.output.startswith("error: ")


def test_gc_terminates_orphans(invoke: Invoke, backend: FakeBackend) -> None:
    node = backend.provision(backend.offers(ONE_GPU)[0], node_launch(RunId("gone")))
    result = invoke("gc")
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "terminated 1 orphaned node(s)",
        f"  {node.node_id} (gone/first)",
    ]
    assert backend.nodes() == []


def test_local_selftest_passes(invoke: Invoke) -> None:
    result = invoke("selftest", "--local", "--step-seconds", "0.01")
    assert result.exit_code == 0, result.output
    assert "lost its node" not in result.output
    assert result.output.strip().endswith("selftest passed")


def test_selftest_runs_through_the_watcher(tmp_path: Path) -> None:
    site = InProcessSite(tmp_path)
    site.backend.add_offer(gpu_offer(price="0.20"), stock=2)
    services = Services(
        runs=RunService(site.store, site.backend, programs=site.programs),
        images=node_images(),
        poll_interval=0.01,
    )
    with _watching(site.watcher):
        result = CliRunner().invoke(
            app, ["selftest", "--yes", "--step-seconds", "0"], obj=lambda: services
        )
    assert result.exit_code == 0, result.output
    assert "terminated 0 orphaned node(s)" in result.output
    assert result.output.strip().endswith("selftest passed")


@contextmanager
def _watching(watcher: RunWatcher) -> Generator[None]:
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(0.02):
            watcher.check_once()

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
