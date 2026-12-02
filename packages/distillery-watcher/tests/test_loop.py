import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from distillery.core.api import Offer, RunId, StageKind, StageName, StageStatus
from distillery.core.run import ActiveRuns, Plan, RunRepository, StageGraph, StageSpec
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing import FakeBackend, InMemoryStore, InProcessLauncher
from distillery.core.watch import RunWatcher, WatcherSettings
from distillery.watcher import watch


def test_watch_relays_a_run_until_stopped(tmp_path: Path) -> None:
    store = InMemoryStore()
    launcher = InProcessLauncher(
        store, tmp_path, settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=20))
    )
    backend = FakeBackend(launcher=launcher)
    backend.add_offer(
        Offer(
            backend="fake",
            offer_id="cpu",
            gpu_type=None,
            gpu_count=0,
            gpu_memory_gb=0,
            price_per_hour=Decimal("0.1"),
            interruptible=True,
        )
    )
    first, second = StageName("first"), StageName("second")
    plan = Plan(
        run_id=RunId("r1"),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        graph=StageGraph(
            stages=(
                StageSpec(name=first, kind=StageKind.NOOP, params={"steps": 2}),
                StageSpec(name=second, kind=StageKind.NOOP, needs=(first,)),
            )
        ),
    )
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    watcher = RunWatcher(store, backend, WatcherSettings(image="distillery@sha256:abc"))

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


def test_a_failing_pass_does_not_stop_the_loop(caplog: pytest.LogCaptureFixture) -> None:
    class Broken(RunWatcher):
        def __init__(self) -> None:
            self.calls = 0

        def check_once(self) -> None:
            self.calls += 1
            raise RuntimeError("boom")

    broken = Broken()

    async def scenario() -> None:
        stop = asyncio.Event()
        loop = asyncio.create_task(watch(broken, 0.001, stop))
        while broken.calls < 3:
            await asyncio.sleep(0.001)
        stop.set()
        await loop

    asyncio.run(scenario())
    assert "watcher pass failed" in caplog.text
