import asyncio
from datetime import timedelta
from pathlib import Path

from distillery.core.api import RunId, StageStatus
from distillery.core.planner import make_plan
from distillery.core.run import ActiveRuns, RunRepository
from distillery.core.stages import builtin_programs
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing import (
    FakeBackend,
    InMemoryStore,
    InProcessLauncher,
    gpu_offer,
    node_environment,
    noop_graph,
)
from distillery.core.watch import RunWatcher
from distillery.watcher import watch


def test_watch_relays_a_run_until_stopped(tmp_path: Path) -> None:
    store = InMemoryStore()
    launcher = InProcessLauncher(
        tmp_path,
        programs=builtin_programs(),
        settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=20)),
    )
    backend = FakeBackend(launcher=launcher)
    backend.add_offer(gpu_offer())
    graph = noop_graph({"steps": 2})
    plan = make_plan(
        graph, run_id=RunId("r1"), image="img", backend=backend, programs=builtin_programs()
    )
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    watcher = RunWatcher(
        store, backend, node_environment=node_environment(store), programs=builtin_programs()
    )

    async def scenario() -> None:
        stop = asyncio.Event()
        loop = asyncio.create_task(watch(watcher, 0.02, stop))
        async with asyncio.timeout(30):
            while ActiveRuns(store).list():
                await asyncio.sleep(0.02)
        stop.set()
        await loop

    asyncio.run(scenario())
    assert all(s.status is StageStatus.SUCCEEDED for s in repo.state().stages.values())
    assert backend.nodes() == []
