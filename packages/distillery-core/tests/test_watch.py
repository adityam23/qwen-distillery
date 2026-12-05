import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from distillery.core.api import (
    AttemptId,
    EventType,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    Offer,
    RunId,
    RunOutcome,
    StageKey,
    StageName,
    StageStatus,
)
from distillery.core.node import NodeEnvironment
from distillery.core.notify import FilteredNotifier
from distillery.core.run import ActiveRuns, Checkpoints, Plan, RunRepository
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing import (
    FakeBackend,
    InMemoryStore,
    InProcessLauncher,
    ManualClock,
    NullLauncher,
    RecordingNotifier,
    RecordingTracker,
)
from distillery.core.watch import RunWatcher, WatcherSettings

FIRST, SECOND = StageName("first"), StageName("second")
T0 = datetime(2026, 1, 1, tzinfo=UTC)
SETTINGS = WatcherSettings(max_capacity_wait=timedelta(minutes=5))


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
    def __init__(
        self, tmp_path: Path, plan: Plan, stock: int = 1, *, nodes_run: bool = True
    ) -> None:
        self.clock = ManualClock(T0)
        self.store = InMemoryStore(self.clock)
        self.launcher = InProcessLauncher(
            self.store,
            tmp_path,
            settings=SupervisorSettings(heartbeat_interval=timedelta(milliseconds=20)),
        )
        self.backend = FakeBackend(launcher=self.launcher if nodes_run else NullLauncher())
        if stock:
            self.backend.add_offer(_offer(), stock=stock)
        self.repo = RunRepository(self.store, plan.run_id)
        self.repo.create(plan)
        self.tracker = RecordingTracker()
        self.watcher = RunWatcher(
            self.store, self.backend, SETTINGS, tracker=self.tracker, clock=self.clock
        )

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
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.SUCCEEDED)]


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
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.STOPPED)]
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


def test_nodes_get_the_node_environment_and_a_lifetime(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, nodes_run=False)
    environment = NodeEnvironment(env={"REGION": "eu"}, secret_env={"KEY": SecretStr("k")})
    env.watcher = RunWatcher(
        env.store, env.backend, SETTINGS, node_environment=environment, clock=env.clock
    )

    env.watcher.check_once()
    launch = env.backend.launches[env.node(FIRST).node_id]
    assert launch.env == {"REGION": "eu"}
    assert launch.secret_env == {"KEY": SecretStr("k")}
    estimate = plan.placements[FIRST].estimated_duration
    assert launch.max_lifetime == estimate + SETTINGS.lifetime_reserve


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
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.FAILED)]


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


def _wait_for_checkpoint(store: InMemoryStore, run_id: RunId, stage: StageName) -> int:
    checkpoints = Checkpoints(store, run_id, stage)
    deadline = time.monotonic() + 30
    while (latest := checkpoints.latest()) is None:
        assert time.monotonic() < deadline, "no checkpoint was saved"
        time.sleep(0.01)
    return latest


def test_a_preempted_stage_restarts_from_its_checkpoint(tmp_path: Path, plan: Plan) -> None:
    slow = plan.model_copy(
        update={
            "graph": plan.graph.model_copy(
                update={
                    "stages": (
                        plan.graph.stages[0].model_copy(
                            update={
                                "params": {
                                    "steps": 400,
                                    "checkpoint_every": 5,
                                    "step_seconds": 0.01,
                                }
                            }
                        ),
                        plan.graph.stages[1],
                    )
                }
            )
        }
    )
    env = _Env(tmp_path, slow)
    env.watcher.check_once()
    lost = env.node(FIRST)
    _wait_for_checkpoint(env.store, slow.run_id, FIRST)

    env.backend.preempt(lost)
    assert isinstance(env.launcher.wait(lost), BaseException)
    env.clock.advance(SETTINGS.lost_after + timedelta(seconds=1))
    env.watcher.check_once()

    first = env.repo.state().stage(FIRST)
    assert [a.outcome for a in first.attempts] == [StageStatus.PREEMPTED, None]
    assert first.attempts[0].node_released
    assert env.backend.status(lost) is NodeStatus.TERMINATED
    retry = env.node(FIRST)
    assert env.launcher.wait(retry) is StageStatus.SUCCEEDED
    assert (tmp_path / retry.node_id / "resume").is_dir()


def test_a_silent_node_is_retried_then_fails_the_stage(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=5, nodes_run=False)
    env.watcher.check_once()
    for _ in range(SETTINGS.max_lost_retries + 1):
        env.clock.advance(SETTINGS.boot_timeout + timedelta(seconds=1))
        env.watcher.check_once()

    first = env.repo.state().stage(FIRST)
    assert first.status is StageStatus.FAILED
    assert len(first.attempts) == SETTINGS.max_lost_retries + 1
    env.watcher.check_once()
    assert env.backend.nodes() == []
    assert env.run_events() == [EventType.RUN_FAILED]


def test_a_live_lease_keeps_the_attempt(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, nodes_run=False)
    env.watcher.check_once()
    attempt = env.repo.state().stage(FIRST).current_attempt
    assert attempt is not None
    env.clock.advance(SETTINGS.boot_timeout)
    env.repo.write_lease(FIRST, attempt.attempt_id)
    env.clock.advance(SETTINGS.lost_after)
    env.watcher.check_once()
    assert env.repo.state().stage(FIRST).current_attempt == attempt


def test_a_claim_without_a_node_is_requeued(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    env.repo.update(
        lambda s: s.start_attempt(
            FIRST, attempt_id=AttemptId("a1"), stage_key=StageKey("k"), now=T0
        )
    )
    env.clock.advance(SETTINGS.boot_timeout + timedelta(seconds=1))
    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert first.status is StageStatus.PENDING
    assert first.attempts[0].outcome is StageStatus.FAILED


def test_notifiers_hear_each_event_once_with_why_a_node_was_lost(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan, stock=5, nodes_run=False)
    notifier = RecordingNotifier()
    watcher = RunWatcher(
        env.store,
        env.backend,
        SETTINGS,
        notifiers=[FilteredNotifier("all", notifier, None)],
        clock=env.clock,
    )
    watcher.check_once()
    env.clock.advance(SETTINGS.boot_timeout + timedelta(seconds=1))
    watcher.check_once()
    watcher.check_once()

    # The manual clock stands still within a pass, so events of one pass share a time and
    # their order in the log is arbitrary.
    assert sorted((e.name, e.message) for e in notifier.sent) == [
        ("stage_failed", "node lost: silent for 0:20:01, node running"),
        ("stage_pending", "restarting from the last checkpoint"),
        ("stage_provisioning", ""),
        ("stage_provisioning", ""),
    ]
