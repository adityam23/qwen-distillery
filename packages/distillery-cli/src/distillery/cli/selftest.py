"""``distillery selftest``: a two-stage noop run that checks a setup end to end.

On real infrastructure the run goes through the user's store, backend and watcher like any
other. ``run_local`` runs the same pipeline in this process on fakes, with one node lost
mid-stage if asked, so the whole flow can be seen without any account.
"""

import tempfile
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

from distillery.core.api.backend import NodeHandle
from distillery.core.api.ids import StageName
from distillery.core.api.stage import StageStatus
from distillery.core.run.checkpoints import Checkpoints
from distillery.core.run.plan import StageGraph
from distillery.core.service import RunService, RunView
from distillery.core.stages.program import builtin_programs
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing.backend import FakeBackend
from distillery.core.testing.launcher import InProcessLauncher
from distillery.core.testing.plugins import node_environment
from distillery.core.testing.samples import FIRST, gpu_offer, noop_graph
from distillery.core.testing.store import InMemoryStore
from distillery.core.watch import RunWatcher, WatcherSettings

LOCAL_IMAGE = "local"


def selftest_graph(*, step_seconds: float = 3.0) -> StageGraph:
    """``first`` checkpoints every 5 steps; ``second`` reads its output."""
    return noop_graph(
        {"steps": 20, "checkpoint_every": 5, "step_seconds": step_seconds},
        {"steps": 5, "step_seconds": step_seconds},
    )


def run_local(
    *,
    lose_node: bool = False,
    step_seconds: float = 0.05,
    on_change: Callable[[RunView], None] = lambda _: None,
    timeout: float = 120,
) -> RunView:
    """Run the selftest in this process on an in-memory store and a fake backend."""
    store = InMemoryStore()
    programs = builtin_programs()
    with tempfile.TemporaryDirectory(prefix="distillery-selftest-") as workdir:
        launcher = InProcessLauncher(
            Path(workdir),
            programs=programs,
            settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=100)),
        )
        backend = FakeBackend(launcher=launcher)
        backend.add_offer(gpu_offer("fake-gpu", "0.20"), stock=2)
        try:
            return _drive(
                RunService(store, backend, programs=programs),
                RunWatcher(
                    store,
                    backend,
                    WatcherSettings(lost_after=timedelta(seconds=1)),
                    node_environment=node_environment(store),
                    programs=programs,
                ),
                backend,
                store,
                lose_node,
                step_seconds,
                on_change,
                timeout,
            )
        finally:
            for node in backend.nodes():
                backend.terminate(node)


def _drive(
    service: RunService,
    watcher: RunWatcher,
    backend: FakeBackend,
    store: InMemoryStore,
    lose_node: bool,
    step_seconds: float,
    on_change: Callable[[RunView], None],
    timeout: float,
) -> RunView:
    plan = service.plan(selftest_graph(step_seconds=step_seconds), image=LOCAL_IMAGE)
    service.start(plan)
    checkpoints = Checkpoints(store, plan.run_id, FIRST)
    deadline = time.monotonic() + timeout
    pending_loss = lose_node

    def on_poll(view: RunView) -> None:
        """What the watcher service and a lost node would do between two polls."""
        nonlocal pending_loss
        if time.monotonic() > deadline:
            raise TimeoutError(f"selftest run {plan.run_id} did not finish in {timeout}s")
        if pending_loss and checkpoints.latest() is not None:
            node = _running_node(view, FIRST)
            if node is not None:
                backend.terminate(node)
                pending_loss = False
        watcher.check_once()

    return service.wait(plan.run_id, poll=0.05, on_change=on_change, on_poll=on_poll)


def _running_node(view: RunView, stage: StageName) -> NodeHandle | None:
    state = view.state.stage(stage)
    attempt = state.current_attempt
    if state.status is not StageStatus.RUNNING or attempt is None:
        return None
    return None if attempt.node is None else attempt.node.handle
