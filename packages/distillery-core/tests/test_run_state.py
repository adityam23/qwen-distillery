from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from distillery.core.api import (
    AttemptId,
    EventType,
    RunEvent,
    RunId,
    StageName,
    StageStatus,
)
from distillery.core.run import (
    AppendLog,
    Attempt,
    CostBasis,
    CostCategory,
    LedgerEntry,
    Plan,
    RunExistsError,
    RunNotFoundError,
    RunRepository,
    RunState,
    StageState,
    StateConflictError,
    UnknownStageError,
    total_usd,
)
from distillery.core.testing import InMemoryStore, ManualClock

FIRST = StageName("first")
T0 = datetime(2026, 1, 1, tzinfo=UTC)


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


def test_create_is_safe_to_repeat_after_a_partial_write(
    repo: RunRepository, store: InMemoryStore, plan: Plan
) -> None:
    repo.create(plan)
    store.delete("runs/r1/state.json")
    repo.create(plan)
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
    etag = store.head("runs/r1/state.json").etag
    repo.update(lambda s: s)
    assert store.head("runs/r1/state.json").etag == etag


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
    assert StageStatus.RELAYING.is_active
    assert not StageStatus.SUCCEEDED.is_active
    assert StageStatus.PREEMPTED.is_resumable
    assert not StageStatus.FAILED.is_resumable


def test_events_and_ledger_append_in_time_order(repo: RunRepository, clock: ManualClock) -> None:
    started = RunEvent(time=clock(), type=EventType.RUN_STARTED, run_id=RunId("r1"))
    repo.events.append(started)
    clock.advance(timedelta(seconds=1))
    changed = RunEvent(
        time=clock(),
        type=EventType.STAGE_STATUS_CHANGED,
        run_id=RunId("r1"),
        stage=FIRST,
        status=StageStatus.RUNNING,
    )
    repo.events.append(changed)
    assert repo.events.read() == [started, changed]

    for amount in ("0.10", "0.25"):
        repo.ledger.append(
            LedgerEntry(
                time=clock(),
                stage=FIRST,
                attempt_id=AttemptId("a1"),
                category=CostCategory.COMPUTE,
                amount_usd=Decimal(amount),
                basis=CostBasis.ESTIMATED,
                source="price x uptime",
            )
        )
    assert total_usd(repo.ledger.read()) == Decimal("0.35")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"type": EventType.STAGE_SHORTENED}, "must name a stage"),
        ({"type": EventType.RUN_STARTED, "stage": FIRST}, "must not name a stage"),
        ({"type": EventType.STAGE_STATUS_CHANGED, "stage": FIRST}, "carry a status"),
        (
            {"type": EventType.STAGE_SHORTENED, "stage": FIRST, "status": StageStatus.RUNNING},
            "carry a status",
        ),
    ],
)
def test_event_fields_must_match_type(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        RunEvent.model_validate({"time": T0, "run_id": "r1", **kwargs})


def test_append_log_needs_a_folder_prefix(store: InMemoryStore) -> None:
    with pytest.raises(ValueError, match="must end"):
        AppendLog(store, "runs/r1/events", RunEvent, ManualClock())
