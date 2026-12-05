from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from distillery.core.api import (
    EventType,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    Offer,
    RunId,
    StageName,
    StageStatus,
)
from distillery.core.run import ActiveRuns, Plan, RunRepository
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing import FakeBackend, InMemoryStore, InProcessLauncher, ManualClock
from distillery.core.watch import RunWatcher, WatcherSettings

FIRST, SECOND = StageName("first"), StageName("second")
T0 = datetime(2026, 1, 1, tzinfo=UTC)
SETTINGS = WatcherSettings(image="distillery@sha256:abc", max_capacity_wait=timedelta(minutes=5))


def _offer(offer_id: str = "cpu", price: str = "0.10") -> Offer:
    return Offer(
        backend="fake",
        offer_id=offer_id,
        gpu_type=None,
        gpu_count=0,
        gpu_memory_gb=0,
        price_per_hour=Decimal(price),
        interruptible=True,
    )


class _Env:
    def __init__(self, tmp_path: Path, plan: Plan, stock: int = 1) -> None:
        self.store = InMemoryStore()
        self.clock = ManualClock(T0)
        self.launcher = InProcessLauncher(
            self.store,
            tmp_path,
            settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=20)),
        )
        self.backend = FakeBackend(launcher=self.launcher)
        if stock:
            self.backend.add_offer(_offer(), stock=stock)
        self.repo = RunRepository(self.store, plan.run_id)
        self.repo.create(plan)
        self.watcher = RunWatcher(self.store, self.backend, SETTINGS, clock=self.clock)

    def node(self, stage: StageName) -> NodeHandle:
        attempt = self.repo.state().stage(stage).current_attempt
        assert attempt is not None
        assert attempt.node is not None
        return attempt.node

    def run_stage(self, stage: StageName) -> None:
        self.watcher.check_once()
        assert self.launcher.wait(self.node(stage)) is StageStatus.SUCCEEDED

    def run_events(self, run_id: RunId | None = None) -> list[EventType]:
        repo = self.repo if run_id is None else RunRepository(self.store, run_id)
        return [e.type for e in repo.events.read() if e.stage is None]


def test_relays_a_two_stage_run_to_the_end(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)

    env.run_stage(FIRST)
    assert env.repo.state().stage(SECOND).status is StageStatus.PENDING
    env.run_stage(SECOND)  # releases the first node, which frees the only offer
    first = env.repo.state().stage(FIRST).attempts[0]
    assert first.node_released

    env.watcher.check_once()
    state = env.repo.state()
    assert all(s.status is StageStatus.SUCCEEDED for s in state.stages.values())
    assert all(a.node_released for s in state.stages.values() for a in s.attempts)
    assert env.backend.nodes() == []
    assert env.run_events() == [EventType.RUN_SUCCEEDED]
    assert ActiveRuns(env.store).list() == []


def test_a_second_run_of_the_same_plan_comes_from_the_cache(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.run_stage(FIRST)
    env.run_stage(SECOND)
    env.watcher.check_once()

    again = plan.model_copy(update={"run_id": RunId("r2")})
    RunRepository(env.store, again.run_id).create(again)
    env.watcher.check_once()

    state = RunRepository(env.store, again.run_id).state()
    assert all(s.status is StageStatus.SUCCEEDED and not s.attempts for s in state.stages.values())
    assert state.stage(SECOND).stage_key == env.repo.state().stage(SECOND).stage_key
    assert env.run_events(again.run_id) == [EventType.RUN_SUCCEEDED]


def test_no_capacity_waits_then_stalls(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert (first.status, first.waiting_since) == (StageStatus.PENDING, T0)

    env.clock.advance(SETTINGS.max_capacity_wait)
    env.watcher.check_once()
    assert env.repo.state().stage(FIRST).status is StageStatus.STALLED
    assert env.run_events() == [EventType.RUN_STOPPED]
    assert ActiveRuns(env.store).list() == []


class _RacedBackend(FakeBackend):
    """Lists offers whose stock another customer takes before we provision."""

    def __init__(self, taken: set[str], launcher: InProcessLauncher) -> None:
        super().__init__(launcher=launcher)
        self._taken = taken

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        if offer.offer_id in self._taken:
            raise NoCapacityError(offer.offer_id)
        return super().provision(offer, launch)


def test_an_offer_gone_out_of_stock_falls_back_to_the_next(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    env.backend = _RacedBackend({"cheap"}, env.launcher)
    env.backend.add_offer(_offer("cheap", "0.05"))
    env.backend.add_offer(_offer("dear", "0.20"))
    env.watcher = RunWatcher(env.store, env.backend, SETTINGS, clock=env.clock)

    env.run_stage(FIRST)
    assert len(env.repo.state().stage(FIRST).attempts) == 1


def test_when_every_offer_is_gone_the_attempt_is_retracted(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    env.backend = _RacedBackend({"cpu"}, env.launcher)
    env.backend.add_offer(_offer())
    env.watcher = RunWatcher(env.store, env.backend, SETTINGS, clock=env.clock)

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert (first.status, first.waiting_since) == (StageStatus.PENDING, T0)
    assert first.attempts[0].outcome is StageStatus.STALLED


def test_a_failed_stage_fails_the_run(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.repo.update(
        lambda s: s.with_stage(
            FIRST, s.stage(FIRST).model_copy(update={"status": StageStatus.FAILED})
        )
    )

    env.watcher.check_once()
    assert env.repo.state().stage(SECOND).status is StageStatus.PENDING
    assert env.run_events() == [EventType.RUN_FAILED]


def test_a_stop_request_starts_nothing(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.repo.update(lambda s: s.model_copy(update={"stop_requested": True}))

    env.watcher.check_once()
    assert env.backend.nodes() == []
    assert env.run_events() == [EventType.RUN_STOPPED]


def test_one_broken_run_does_not_stop_the_others(
    tmp_path: Path, plan: Plan, caplog: pytest.LogCaptureFixture
) -> None:
    env = _Env(tmp_path, plan)
    ActiveRuns(env.store).add(RunId("missing"))

    env.run_stage(FIRST)
    assert "checking run missing failed" in caplog.text
