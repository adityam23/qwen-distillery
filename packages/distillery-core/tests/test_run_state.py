from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from distillery.core.api import (
    AttemptId,
    EventType,
    NodeHandle,
    RunEvent,
    RunId,
    RunOutcome,
    StageKey,
    StageName,
    StageStatus,
)
from distillery.core.run import (
    ActiveRuns,
    AppendLog,
    Attempt,
    AttemptNode,
    CostBasis,
    CostCategory,
    LedgerEntry,
    NothingToResumeError,
    Plan,
    RunExistsError,
    RunNotFoundError,
    RunRepository,
    RunState,
    StageState,
    StaleAttemptError,
    StateConflictError,
    UnknownStageError,
    cost_usd,
    total_usd,
)
from distillery.core.run.layout import RunLayout
from distillery.core.testing import FIRST, SECOND, T0, InMemoryStore, ManualClock, node_tags


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(T0)


@pytest.fixture
def store(clock: ManualClock) -> InMemoryStore:
    return InMemoryStore(clock)


@pytest.fixture
def repo(store: InMemoryStore, clock: ManualClock) -> RunRepository:
    return RunRepository(store, RunId("r1"), clock=clock)


class ClaimLostError(Exception):
    pass


def claim(state: RunState) -> RunState:
    stage = state.stage(FIRST)
    if stage.status is not StageStatus.PENDING:
        raise ClaimLostError
    attempt = Attempt(attempt_id=AttemptId("a1"), started_at=T0)
    return state.with_stage(FIRST, StageState(status=StageStatus.PROVISIONING, attempts=(attempt,)))


def test_create_writes_plan_and_pending_state(repo: RunRepository, plan: Plan) -> None:
    state = repo.create(plan)
    assert repo.plan() == plan
    assert repo.state() == state
    assert {s.status for s in state.stages.values()} == {StageStatus.PENDING}
    assert state.stage(FIRST).current_attempt is None


@pytest.mark.parametrize("written", ["plan", "plan and state"])
def test_create_is_safe_to_repeat_after_a_partial_write(
    repo: RunRepository, store: InMemoryStore, plan: Plan, written: str
) -> None:
    repo.create(plan)
    ActiveRuns(store).remove(plan.run_id)
    if written == "plan":
        store.delete(RunLayout(plan.run_id).state)
    repo.create(plan)
    assert ActiveRuns(store).list() == [plan.run_id]


def test_create_refuses_a_run_that_has_moved_on(repo: RunRepository, plan: Plan) -> None:
    repo.create(plan)
    repo.update(claim)
    with pytest.raises(RunExistsError):
        repo.create(plan)


def test_create_refuses_a_different_plan_or_run(repo: RunRepository, plan: Plan) -> None:
    repo.create(plan)
    changed = plan.model_copy(update={"created_at": T0 + timedelta(1)})
    with pytest.raises(RunExistsError):
        repo.create(changed)
    with pytest.raises(ValueError, match="r2"):
        repo.create(plan.model_copy(update={"run_id": RunId("r2")}))


def test_missing_run_raises(repo: RunRepository) -> None:
    with pytest.raises(RunNotFoundError):
        repo.state()
    with pytest.raises(RunNotFoundError):
        repo.plan()


def test_update_applies_change_and_skips_no_op_writes(
    repo: RunRepository, store: InMemoryStore, plan: Plan
) -> None:
    repo.create(plan)
    new = repo.update(claim)
    assert repo.state() == new
    attempt = new.stage(FIRST).current_attempt
    assert attempt is not None
    assert attempt.attempt_id == "a1"
    state_key = RunLayout(repo.run_id).state
    etag = store.head(state_key).etag
    repo.update(lambda s: s)
    assert store.head(state_key).etag == etag


def test_update_reapplies_change_after_a_concurrent_write(
    repo: RunRepository, store: InMemoryStore, plan: Plan
) -> None:
    repo.create(plan)
    other = RunRepository(store, RunId("r1"))
    calls: list[int] = []

    def stop_and_race(state: RunState) -> RunState:
        calls.append(1)
        if len(calls) == 1:
            other.update(claim)
        return state.model_copy(update={"stop_requested": True})

    result = repo.update(stop_and_race)
    assert len(calls) == 2
    assert result.stop_requested
    assert result.stage(FIRST).status is StageStatus.PROVISIONING


def test_change_that_no_longer_applies_raises_its_own_error(
    repo: RunRepository, plan: Plan
) -> None:
    repo.create(plan)
    repo.update(claim)
    with pytest.raises(ClaimLostError):
        repo.update(claim)


def test_update_gives_up_after_max_tries(store: InMemoryStore, plan: Plan) -> None:
    repo = RunRepository(store, RunId("r1"), max_update_tries=2)
    repo.create(plan)
    rival = RunRepository(store, RunId("r1"))
    flip = [False]

    def always_raced(state: RunState) -> RunState:
        flip[0] = not flip[0]
        rival.update(lambda s: s.model_copy(update={"stop_requested": flip[0]}))
        return state.with_stage(FIRST, StageState(status=StageStatus.STALLED))

    with pytest.raises(StateConflictError):
        repo.update(always_raced)


def test_unknown_stage(repo: RunRepository, plan: Plan) -> None:
    state = repo.create(plan)
    with pytest.raises(UnknownStageError):
        state.stage(StageName("nope"))
    with pytest.raises(UnknownStageError):
        state.with_stage(StageName("nope"), StageState())


def test_status_groups() -> None:
    assert StageStatus.FINALIZING.is_active
    assert not StageStatus.SUCCEEDED.is_active
    assert StageStatus.PREEMPTED.is_resumable
    assert not StageStatus.FAILED.is_resumable


def _named(events: list[RunEvent]) -> list[tuple[str, str | None, str]]:
    return [(e.name, e.attempt_id, e.message) for e in events]


def test_each_change_of_state_records_its_events(
    repo: RunRepository, plan: Plan, clock: ManualClock
) -> None:
    a1 = AttemptId("a1")
    repo.create(plan)
    clock.advance(timedelta(seconds=1))
    repo.update(lambda s: s.start_attempt(FIRST, attempt_id=a1, stage_key=StageKey("k"), now=T0))
    repo.update(lambda s: s.note_waiting(SECOND, now=T0))
    repo.update(
        lambda s: s.requeue_lost(
            FIRST, attempt_id=a1, outcome=StageStatus.PREEMPTED, now=T0, reason="node gone"
        )
    )
    repo.update(lambda s: s.stall(FIRST, reason="no offer"))
    repo.update(lambda s: s.settle(RunOutcome.STOPPED))

    events = repo.events()
    assert _named(events) == [
        ("run_started", None, ""),
        ("stage_provisioning", "a1", ""),
        ("stage_preempted", "a1", "node gone"),
        ("stage_pending", None, "restarting from the last checkpoint"),
        ("stage_stalled", None, "no offer"),
        ("run_stopped", None, ""),
    ]
    assert events[0].time == plan.created_at
    assert {e.time for e in events[1:]} == {T0 + timedelta(seconds=1)}
    assert _named(repo.events(start=4)) == _named(events[4:])


def test_an_event_its_writer_did_not_write_is_written_by_the_next_reader_or_writer(
    repo: RunRepository, store: InMemoryStore, plan: Plan
) -> None:
    layout = RunLayout(plan.run_id)
    repo.create(plan)
    store.delete(layout.event(0))
    RunRepository(store, plan.run_id).update(lambda s: s.stall(FIRST, reason="no offer"))
    store.delete(layout.event(1))
    reader = RunRepository(store, plan.run_id)
    assert [e.name for e in reader.events()] == ["run_started", "stage_stalled"]


def _compute(clock: ManualClock, amount: str) -> LedgerEntry:
    return LedgerEntry(
        time=clock(),
        stage=FIRST,
        attempt_id=AttemptId("a1"),
        category=CostCategory.COMPUTE,
        amount_usd=Decimal(amount),
        basis=CostBasis.ESTIMATED,
        source="price x uptime",
    )


def test_ledger_entries_add_up_and_each_name_is_written_once(
    repo: RunRepository, clock: ManualClock
) -> None:
    assert repo.ledger.append("b", _compute(clock, "0.25"))
    assert repo.ledger.append("a", _compute(clock, "0.10"))
    assert not repo.ledger.append("a", _compute(clock, "9"))
    assert [e.amount_usd for e in repo.ledger.read()] == [Decimal("0.10"), Decimal("0.25")]
    assert total_usd(repo.ledger.read()) == Decimal("0.35")


def test_cost_is_price_times_duration_to_a_hundredth_of_a_cent() -> None:
    assert cost_usd(Decimal("0.34"), timedelta(minutes=10)) == Decimal("0.0567")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        (
            {"type": EventType.STAGE_STATUS_CHANGED, "status": StageStatus.RUNNING},
            "must name a stage",
        ),
        ({"type": EventType.RUN_STARTED, "stage": FIRST}, "must not name a stage"),
        ({"type": EventType.STAGE_STATUS_CHANGED, "stage": FIRST}, "carry a status"),
    ],
)
def test_event_fields_must_match_type(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        RunEvent.model_validate({"time": T0, "run_id": "r1", **kwargs})


def test_append_log_needs_a_folder_prefix(store: InMemoryStore) -> None:
    with pytest.raises(ValueError, match="must end"):
        AppendLog(store, "no-folder", RunEvent)


def test_stage_lifecycle_methods(plan: Plan) -> None:
    key, a1 = StageKey("k"), AttemptId("a1")
    state = RunState.for_plan(plan)
    waiting = state.note_waiting(FIRST, now=T0)
    assert waiting.stage(FIRST).waiting_since == T0
    assert waiting.note_waiting(FIRST, now=T0 + timedelta(1)) is waiting

    started = waiting.start_attempt(FIRST, attempt_id=a1, stage_key=key, now=T0)
    first = started.stage(FIRST)
    assert (first.status, first.stage_key, first.waiting_since) == (
        StageStatus.PROVISIONING,
        key,
        None,
    )
    with pytest.raises(StaleAttemptError):
        started.start_attempt(FIRST, attempt_id=AttemptId("a2"), stage_key=key, now=T0)

    retracted = started.retract_attempt(FIRST, attempt_id=a1, now=T0, reason="no node")
    assert retracted.stage(FIRST).status is StageStatus.PENDING
    assert retracted.stage(FIRST).attempts[0].outcome is StageStatus.STALLED
    assert (
        retracted.stall(FIRST, reason="waited too long").stage(FIRST).status is StageStatus.STALLED
    )

    handle = NodeHandle(backend="fake", node_id="n1", tags=node_tags(plan.run_id, FIRST, a1))
    node = AttemptNode(handle=handle, price_per_hour=Decimal("0.10"))
    with_node = started.with_node(FIRST, attempt_id=a1, node=node)
    assert with_node.stage(FIRST).attempts[0].node == node
    with pytest.raises(StaleAttemptError):
        with_node.retract_attempt(FIRST, attempt_id=a1, now=T0, reason="no node")
    with pytest.raises(StaleAttemptError):
        with_node.with_node(FIRST, attempt_id=AttemptId("other"), node=node)
    released = with_node.release_node(FIRST, attempt_id=a1)
    assert released.stage(FIRST).attempts[0].node_released

    cached = state.complete_from_cache(FIRST, stage_key=key)
    assert (cached.stage(FIRST).status, cached.stage(FIRST).stage_key) == (
        StageStatus.SUCCEEDED,
        key,
    )


def test_create_marks_the_run_active(store: InMemoryStore, plan: Plan) -> None:
    RunRepository(store, plan.run_id).create(plan)
    active = ActiveRuns(store)
    assert active.list() == [plan.run_id]
    assert active.contains(plan.run_id)
    active.remove(plan.run_id)
    assert active.list() == []
    assert not active.contains(plan.run_id)


def _requests_for(store: InMemoryStore, key: str) -> list[str]:
    return [method for method, target in store.requests if target == key]


def test_the_plan_is_read_once(store: InMemoryStore, plan: Plan) -> None:
    RunRepository(store, plan.run_id).create(plan)
    reader = RunRepository(store, plan.run_id)
    assert reader.plan() == reader.plan() == plan
    assert _requests_for(store, RunLayout(plan.run_id).plan).count("get") == 1


def test_an_update_after_a_write_needs_no_read(store: InMemoryStore, plan: Plan) -> None:
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    store.requests.clear()
    repo.update(claim)
    assert _requests_for(store, RunLayout(plan.run_id).state) == ["put"]


def test_the_state_is_sent_again_only_once_it_changed(store: InMemoryStore, plan: Plan) -> None:
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    store.requests.clear()
    assert repo.state() == repo.known_state()
    changed = RunRepository(store, plan.run_id).update(claim)
    assert repo.state() == changed
    assert _requests_for(store, RunLayout(plan.run_id).state) == [
        "not modified",
        "get",
        "put",
        "get",
    ]


def test_an_update_on_a_stale_state_reads_and_applies_again(
    store: InMemoryStore, plan: Plan
) -> None:
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    RunRepository(store, plan.run_id).update(
        lambda s: s.model_copy(update={"stop_requested": True})
    )
    store.requests.clear()
    written = repo.update(claim)
    assert written.stop_requested
    assert written.stage(FIRST).status is StageStatus.PROVISIONING
    assert _requests_for(store, RunLayout(plan.run_id).state) == ["put", "get", "put"]
    assert repo.state() == written


def test_a_change_that_no_longer_applies_to_the_known_state_is_checked_on_the_stored_one(
    store: InMemoryStore, plan: Plan
) -> None:
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    RunRepository(store, plan.run_id).update(claim)
    with pytest.raises(ClaimLostError):
        repo.update(claim)


def test_resume_restarts_every_wait_for_capacity(plan: Plan) -> None:
    waiting = StageState(waiting_since=T0)
    state = RunState.for_plan(plan).with_stage(FIRST, waiting)
    state = state.model_copy(update={"stop_requested": True}).settle(RunOutcome.STOPPED)
    stalled = StageState(status=StageStatus.STALLED, waiting_since=T0)

    resumed = state.with_stage(SECOND, stalled).resume()
    assert (resumed.stop_requested, resumed.outcome) == (False, None)
    assert {name: (s.status, s.waiting_since) for name, s in resumed.stages.items()} == {
        FIRST: (StageStatus.PENDING, None),
        SECOND: (StageStatus.PENDING, None),
    }


def test_resume_leaves_finished_stages_and_refuses_a_finished_run(plan: Plan) -> None:
    done = StageState(status=StageStatus.SUCCEEDED)
    state = RunState.for_plan(plan).with_stage(FIRST, done)
    stopped = state.with_stage(SECOND, StageState(status=StageStatus.STOPPED_USER))
    assert stopped.resume().stage(FIRST) == done

    finished = state.with_stage(SECOND, done)
    assert finished.resume() == finished
    with pytest.raises(NothingToResumeError):
        finished.settle(RunOutcome.SUCCEEDED).resume()


def test_each_resume_that_changes_the_run_is_a_new_generation(plan: Plan) -> None:
    stopped = RunState.for_plan(plan).model_copy(update={"stop_requested": True})
    resumed = stopped.resume()
    assert (stopped.generation, resumed.generation) == (0, 1)
    assert resumed.resume() == resumed
