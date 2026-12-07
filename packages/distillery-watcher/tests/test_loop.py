import asyncio
from pathlib import Path

from distillery.core.api import RunId, StageStatus
from distillery.core.planner import make_plan
from distillery.core.run import ActiveRuns, RunRepository
from distillery.core.testing import InProcessSite, gpu_offer, node_images, noop_graph
from distillery.watcher import watch


def test_watch_relays_a_run_until_stopped(tmp_path: Path) -> None:
    site = InProcessSite(tmp_path)
    site.backend.add_offer(gpu_offer())
    graph = noop_graph({"steps": 2})
    plan = make_plan(
        graph,
        run_id=RunId("r1"),
        images=node_images(),
        backend=site.backend,
        programs=site.programs,
    )
    repo = RunRepository(site.store, plan.run_id)
    repo.create(plan)

    async def scenario() -> None:
        stop = asyncio.Event()
        loop = asyncio.create_task(watch(site.watcher, 0.02, stop))
        async with asyncio.timeout(30):
            while ActiveRuns(site.store).list():
                await asyncio.sleep(0.02)
        stop.set()
        await loop

    asyncio.run(scenario())
    assert all(s.status is StageStatus.SUCCEEDED for s in repo.state().stages.values())
    assert site.backend.nodes() == []
