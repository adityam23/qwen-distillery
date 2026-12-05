"""``distillery selftest``: a two-stage noop run that checks a setup end to end.

On real infrastructure the run goes through the user's store, backend and watcher like any
other. ``run_local`` runs the same pipeline in this process on fakes, with one simulated
preemption if asked, so the whole flow can be seen without any account.
"""

import tempfile
import time
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from distillery.core.api.backend import NodeHandle, Offer, ResourceRequirement
from distillery.core.api.ids import StageName
from distillery.core.api.stage import StageKind, StageStatus
from distillery.core.run.checkpoints import Checkpoints
from distillery.core.run.plan import StageGraph, StageSpec
from distillery.core.service import RunService, RunView
from distillery.core.stages.program import builtin_programs
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing.backend import FakeBackend
from distillery.core.testing.launcher import InProcessLauncher
from distillery.core.testing.store import InMemoryStore
from distillery.core.watch import RunWatcher, WatcherSettings

FIRST, SECOND = StageName("first"), StageName("second")
LOCAL_IMAGE = "local"


def selftest_graph(*, steps: int = 20, step_seconds: float = 3.0, gpu_count: int = 1) -> StageGraph:
    """``first`` checkpoints every 5 steps; ``second`` reads its output."""
    resources = ResourceRequirement(gpu_count=gpu_count)
    return StageGraph(
        stages=(
            StageSpec(
                name=FIRST,
                kind=StageKind.NOOP,
                params={"steps": steps, "checkpoint_every": 5, "step_seconds": step_seconds},
                resources=resources,
            ),
            StageSpec(
                name=SECOND,
                kind=StageKind.NOOP,
                params={"steps": 5, "step_seconds": step_seconds},
                needs=(FIRST,),
                resources=resources,
            ),
        )
    )


def run_local(
    *,
    preempt: bool = False,
    step_seconds: float = 0.05,
    on_change: Callable[[RunView], None] = lambda _: None,
    timeout: float = 120,
) -> RunView:
    """Run the selftest in this process on an in-memory store and a fake backend."""
    store = InMemoryStore()
    programs = builtin_programs()
    with tempfile.TemporaryDirectory(prefix="distillery-selftest-") as workdir:
        launcher = InProcessLauncher(
            store,
            Path(workdir),
            programs=programs,
            settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=100)),
        )
        backend = FakeBackend(launcher=launcher)
        backend.add_offer(
            Offer(
                backend=backend.name,
                offer_id="fake-gpu",
                gpu_type="FAKE",
                gpu_count=1,
                gpu_memory_gb=24,
                price_per_hour=Decimal("0.20"),
                interruptible=True,
            ),
            stock=2,
        )
        try:
            return _drive(
                RunService(store, backend, programs=programs),
                RunWatcher(
                    store,
                    backend,
                    WatcherSettings(lost_after=timedelta(seconds=1)),
                    programs=programs,
                ),
                backend,
                store,
                preempt,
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
    preempt: bool,
    step_seconds: float,
    on_change: Callable[[RunView], None],
    timeout: float,
) -> RunView:
    plan = service.plan(selftest_graph(step_seconds=step_seconds), image=LOCAL_IMAGE)
    service.start(plan)
    checkpoints = Checkpoints(store, plan.run_id, FIRST)
    deadline = time.monotonic() + timeout
    last: RunView | None = None
    while True:
        watcher.check_once()
        view = service.view(plan.run_id)
        if last is None or view.state != last.state:
            on_change(view)
        last = view
        if not view.active:
            return view
        if preempt and checkpoints.latest() is not None:
            node = _running_node(view, FIRST)
            if node is not None:
                backend.preempt(node)
                preempt = False
        if time.monotonic() > deadline:
            raise TimeoutError(f"selftest run {plan.run_id} did not finish in {timeout}s")
        time.sleep(0.05)


def _running_node(view: RunView, stage: StageName) -> NodeHandle | None:
    state = view.state.stage(stage)
    attempt = state.current_attempt
    if state.status is not StageStatus.RUNNING or attempt is None:
        return None
    return attempt.node
