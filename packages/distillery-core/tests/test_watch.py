import time
from collections.abc import Iterator, Sequence
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from distillery.core.api import (
    AttemptId,
    EventType,
    LaunchRejectedError,
    NoCapacityError,
    NodeHandle,
    NodeStatus,
    ObjectInfo,
    RunId,
    RunOutcome,
    StageName,
    StageStatus,
)
from distillery.core.node import NodeEnvironment
from distillery.core.notify import FilteredNotifier
from distillery.core.run import ActiveRuns, Plan, RunRepository
from distillery.core.run.layout import RunLayout
from distillery.core.run.ledger import cost_usd
from distillery.core.testing import (
    FIRST,
    ONE_GPU,
    SECOND,
    T0,
    InProcessSite,
    ManualClock,
    RecordingNotifier,
    RecordingTracker,
    gpu_offer,
    node_launch,
    start_attempt,
)
from distillery.core.watch import WatcherSettings

SETTINGS = WatcherSettings(max_capacity_wait=timedelta(minutes=5))


class _Env:
    def __init__(
        self,
        tmp_path: Path,
        plan: Plan,
        stock: int = 1,
        *,
        nodes_run: bool = True,
        notifiers: Sequence[FilteredNotifier] = (),
        environment: NodeEnvironment | None = None,
    ) -> None:
        self.clock = ManualClock(T0)
        self.tracker = RecordingTracker()
        site = InProcessSite(
            tmp_path,
            settings=SETTINGS,
            clock=self.clock,
            tracker=self.tracker,
            notifiers=notifiers,
            nodes_run=nodes_run,
            environment=environment,
        )
        self.store, self.launcher, self.backend, self.watcher = (
            site.store,
            site.launcher,
            site.backend,
            site.watcher,
        )
        if stock:
            self.backend.add_offer(gpu_offer(), stock=stock)
        self.repo = RunRepository(self.store, plan.run_id)
        self.repo.create(plan)

    def node(self, stage: StageName) -> NodeHandle:
        attempt = self.repo.state().stage(stage).current_attempt
        assert attempt is not None
        assert attempt.node is not None
        return attempt.node.handle

    def run_stage(self, stage: StageName) -> None:
        self.watcher.check_once()
        assert self.launcher.wait(self.node(stage)) is StageStatus.SUCCEEDED

    def stage_messages(self, stage: StageName) -> list[str]:
        return [e.message for e in self.repo.events() if e.stage == stage]

    def run_events(self, run_id: RunId | None = None) -> list[EventType]:
        repo = self.repo if run_id is None else RunRepository(self.store, run_id)
        return [e.type for e in repo.events() if e.stage is None]


def test_relays_a_two_stage_run_to_the_end(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)

    env.run_stage(FIRST)
    assert env.repo.state().stage(SECOND).status is StageStatus.PENDING
    env.clock.advance(timedelta(minutes=30))
    env.run_stage(SECOND)
    first = env.repo.state().stage(FIRST).attempts[0]
    assert first.node_released
    (booked,) = env.repo.ledger.read()
    assert (booked.stage, booked.attempt_id) == (FIRST, first.attempt_id)
    assert booked.amount_usd == Decimal("0.05")

    env.watcher.check_once()
    state = env.repo.state()
    assert all(s.status is StageStatus.SUCCEEDED for s in state.stages.values())
    assert all(a.node_released for s in state.stages.values() for a in s.attempts)
    assert [e.stage for e in env.repo.ledger.read()] == [FIRST, SECOND]
    assert env.backend.nodes() == []
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_SUCCEEDED]
    assert ActiveRuns(env.store).list() == []
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.SUCCEEDED)]


def test_a_run_is_announced_ended_once_when_settling_is_repeated(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan)
    env.run_stage(FIRST)
    env.run_stage(SECOND)
    env.watcher.check_once()
    ActiveRuns(env.store).add(plan.run_id)

    env.watcher.check_once()
    assert env.repo.state().outcome is RunOutcome.SUCCEEDED
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_SUCCEEDED]
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.SUCCEEDED)]
    assert ActiveRuns(env.store).list() == []


def test_a_settled_run_stays_active_until_its_events_are_relayed(
    tmp_path: Path, plan: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    notifier = RecordingNotifier()
    env = _Env(tmp_path, plan, notifiers=[FilteredNotifier("all", notifier, None)])
    env.run_stage(FIRST)
    env.run_stage(SECOND)

    def unreachable(*_: object) -> None:
        raise OSError("cannot record what was sent")

    with monkeypatch.context() as patched:
        patched.setattr(RunRepository, "mark_notified", unreachable)
        env.watcher.check_once()
    assert env.repo.state().outcome is RunOutcome.SUCCEEDED
    assert ActiveRuns(env.store).list() == [plan.run_id]

    notifier.sent.clear()
    env.watcher.check_once()
    assert [e.name for e in notifier.sent][-1] == "run_succeeded"
    assert ActiveRuns(env.store).list() == []


def test_a_second_run_of_the_same_plan_comes_from_the_cache_on_any_image(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan)
    env.run_stage(FIRST)
    env.run_stage(SECOND)
    env.watcher.check_once()

    again = plan.model_copy(update={"run_id": RunId("r2"), "image": "img@sha256:new"})
    RunRepository(env.store, again.run_id).create(again)
    env.watcher.check_once()

    state = RunRepository(env.store, again.run_id).state()
    assert all(s.status is StageStatus.SUCCEEDED and not s.attempts for s in state.stages.values())
    assert state.stage(SECOND).stage_key == env.repo.state().stage(SECOND).stage_key
    assert env.run_events(again.run_id) == [EventType.RUN_STARTED, EventType.RUN_SUCCEEDED]


def test_no_capacity_waits_then_stalls(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert (first.status, first.waiting_since) == (StageStatus.PENDING, T0)

    env.clock.advance(SETTINGS.max_capacity_wait)
    env.watcher.check_once()
    assert env.repo.state().stage(FIRST).status is StageStatus.STALLED
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_STOPPED]
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.STOPPED)]
    assert ActiveRuns(env.store).list() == []


def test_nodes_get_the_node_environment_and_a_deadline(tmp_path: Path, plan: Plan) -> None:
    environment = NodeEnvironment(env={"REGION": "eu"}, secret_env={"KEY": SecretStr("k")})
    env = _Env(tmp_path, plan, nodes_run=False, environment=environment)

    env.watcher.check_once()
    launch = env.backend.launches[env.node(FIRST).node_id]
    assert launch.env == {"REGION": "eu"}
    assert launch.secret_env == {"KEY": SecretStr("k")}
    estimate = plan.placements[FIRST].estimated_duration
    assert launch.deadline == env.clock() + estimate + SETTINGS.lifetime_reserve


def test_an_offer_gone_out_of_stock_falls_back_to_the_next(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    env.backend.add_offer(gpu_offer("cheap", "0.05"))
    env.backend.add_offer(gpu_offer("dear", "0.20"))
    env.backend.fail_provision("cheap", NoCapacityError("cheap is gone"))

    env.run_stage(FIRST)
    assert len(env.repo.state().stage(FIRST).attempts) == 1


def test_when_every_offer_is_gone_the_attempt_is_retracted(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.backend.fail_provision("gpu", NoCapacityError("gpu is gone"))

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert (first.status, first.waiting_since) == (StageStatus.PENDING, T0)
    assert first.attempts[0].outcome is StageStatus.STALLED
    assert "no offer could be placed; the last said: gpu is gone" in env.stage_messages(FIRST)


def test_a_rejected_launch_stalls_the_stage_at_once(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.backend.add_offer(gpu_offer("dear", "0.20"))
    env.backend.fail_provision("gpu", LaunchRejectedError("402 balance too low"))

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert first.status is StageStatus.STALLED
    assert [a.outcome for a in first.attempts] == [StageStatus.STALLED]
    assert env.backend.nodes() == []
    assert "the backend rejected the launch: 402 balance too low" in env.stage_messages(FIRST)


def test_a_provisioning_error_is_retried_without_counting_a_loss(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan)
    env.backend.fail_provision("gpu", TimeoutError("read timed out"))

    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert (first.status, first.waiting_since) == (StageStatus.PENDING, T0)
    assert "provisioning failed: read timed out" in env.stage_messages(FIRST)

    env.backend.fail_provision("gpu", None)
    env.run_stage(FIRST)
    outcomes = [a.outcome for a in env.repo.state().stage(FIRST).attempts]
    assert outcomes == [StageStatus.STALLED, StageStatus.SUCCEEDED]


def test_a_failed_stage_fails_the_run(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.repo.update(
        lambda s: s.with_stage(
            FIRST, s.stage(FIRST).model_copy(update={"status": StageStatus.FAILED})
        )
    )

    env.watcher.check_once()
    assert env.repo.state().stage(SECOND).status is StageStatus.PENDING
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_FAILED]
    assert env.tracker.ended_runs == [(plan.run_id, RunOutcome.FAILED)]


def test_a_stop_request_starts_nothing(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan)
    env.repo.update(lambda s: s.model_copy(update={"stop_requested": True}))

    env.watcher.check_once()
    assert env.backend.nodes() == []
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_STOPPED]


def test_one_broken_run_does_not_stop_the_others(
    tmp_path: Path, plan: Plan, caplog: pytest.LogCaptureFixture
) -> None:
    env = _Env(tmp_path, plan)
    ActiveRuns(env.store).add(RunId("missing"))

    env.run_stage(FIRST)
    assert "checking run missing failed" in caplog.text


def test_a_pass_that_cannot_list_the_runs_still_sweeps_orphans(
    tmp_path: Path, plan: Plan, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _Env(tmp_path, plan)
    env.backend.provision(env.backend.offers(ONE_GPU)[0], node_launch())

    def unreachable(prefix: str) -> Iterator[ObjectInfo]:
        raise OSError(f"cannot list {prefix}")

    monkeypatch.setattr(env.store, "list", unreachable)
    env.watcher.check_once()
    assert "listing the active runs failed" in caplog.text
    assert env.backend.nodes() == []


def test_a_failed_orphan_sweep_is_logged_and_the_runs_go_on(
    tmp_path: Path, plan: Plan, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _Env(tmp_path, plan)

    def unreachable() -> list[NodeHandle]:
        raise OSError("cannot list nodes")

    monkeypatch.setattr(env.backend, "nodes", unreachable)
    env.watcher.check_once()
    assert "orphan cleanup failed" in caplog.text
    assert env.repo.state().stage(FIRST).current_attempt is not None


def _wait_for_checkpoint(repo: RunRepository, stage: StageName) -> None:
    deadline = time.monotonic() + 30
    while repo.state().stage(stage).checkpoint is None:
        assert time.monotonic() < deadline, "no checkpoint was saved"
        time.sleep(0.01)


def test_a_stage_that_lost_its_node_restarts_from_its_checkpoint(
    tmp_path: Path, plan: Plan
) -> None:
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
    _wait_for_checkpoint(env.repo, FIRST)

    env.backend.terminate(lost)
    assert isinstance(env.launcher.wait(lost), BaseException)
    saved = env.repo.state().stage(FIRST).checkpoint
    assert saved is not None
    env.clock.advance(SETTINGS.lost_after + timedelta(seconds=1))
    env.watcher.check_once()

    first = env.repo.state().stage(FIRST)
    assert [a.outcome for a in first.attempts] == [StageStatus.FAILED, None]
    assert first.attempts[0].node_released
    assert env.backend.status(lost) is NodeStatus.TERMINATED
    retry = env.node(FIRST)
    assert env.launcher.wait(retry) is StageStatus.SUCCEEDED
    resumed_from = RunLayout(slow.run_id).checkpoint(FIRST, saved.attempt_id, saved.step)
    assert ("get", resumed_from) in env.store.requests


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
    assert env.run_events() == [EventType.RUN_STARTED, EventType.RUN_FAILED]


def test_a_node_lost_after_its_deadline_is_billed_until_the_deadline(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan, nodes_run=False)
    env.watcher.check_once()
    lifetime = plan.placements[FIRST].estimated_duration + SETTINGS.lifetime_reserve
    env.clock.advance(lifetime + timedelta(days=2))
    env.watcher.check_once()

    (booked,) = env.repo.ledger.read()
    assert booked.amount_usd == cost_usd(gpu_offer().price_per_hour, lifetime)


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


def test_an_old_attempt_lease_does_not_speak_for_the_current_one(
    tmp_path: Path, plan: Plan
) -> None:
    env = _Env(tmp_path, plan, nodes_run=False)
    env.watcher.check_once()
    attempt = env.repo.state().stage(FIRST).current_attempt
    assert attempt is not None
    env.clock.advance(SETTINGS.boot_timeout)
    env.repo.write_lease(FIRST, attempt.attempt_id)
    env.repo.write_lease(FIRST, AttemptId("an-old-attempt"))
    env.clock.advance(timedelta(seconds=1))
    env.watcher.check_once()
    assert env.repo.state().stage(FIRST).current_attempt == attempt


def test_a_claim_without_a_node_is_requeued(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    start_attempt(env.repo, FIRST, "a1")
    env.clock.advance(SETTINGS.boot_timeout + timedelta(seconds=1))
    env.watcher.check_once()
    first = env.repo.state().stage(FIRST)
    assert first.status is StageStatus.PENDING
    assert first.attempts[0].outcome is StageStatus.FAILED


def test_notifiers_hear_each_event_once_with_why_a_node_was_lost(
    tmp_path: Path, plan: Plan
) -> None:
    notifier = RecordingNotifier()
    env = _Env(
        tmp_path,
        plan,
        stock=5,
        nodes_run=False,
        notifiers=[FilteredNotifier("all", notifier, None)],
    )
    env.watcher.check_once()
    env.clock.advance(SETTINGS.boot_timeout + timedelta(seconds=1))
    env.watcher.check_once()
    env.watcher.check_once()

    assert [(e.name, e.message) for e in notifier.sent] == [
        ("run_started", ""),
        ("stage_provisioning", ""),
        ("stage_failed", "node lost: silent for 0:20:01, node running"),
        ("stage_pending", "restarting from the last checkpoint"),
        ("stage_provisioning", ""),
    ]


def test_a_quiet_pass_reads_each_run_once_and_sends_nothing(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    env.watcher.check_once()
    env.store.requests.clear()
    env.watcher.check_once()
    layout = RunLayout(plan.run_id)
    assert [r for r in env.store.requests if r[1].startswith(layout.root)] == [
        ("not modified", layout.state)
    ]


def test_orphans_are_swept_once_per_interval(tmp_path: Path, plan: Plan) -> None:
    env = _Env(tmp_path, plan, stock=0)
    above_the_cap = gpu_offer("spare", "5")
    env.backend.add_offer(above_the_cap, stock=2)

    def orphan() -> NodeHandle:
        return env.backend.provision(above_the_cap, node_launch(plan.run_id, FIRST, "gone"))

    first = orphan()
    env.watcher.check_once()
    assert env.backend.status(first) is NodeStatus.TERMINATED
    second = orphan()
    env.watcher.check_once()
    assert env.backend.status(second) is not NodeStatus.TERMINATED
    env.clock.advance(SETTINGS.orphan_sweep_interval)
    env.watcher.check_once()
    assert env.backend.status(second) is NodeStatus.TERMINATED
