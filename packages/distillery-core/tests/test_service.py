from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from distillery.core.api import (
    AttemptId,
    EventType,
    NodeLaunch,
    NodeTags,
    Offer,
    ResourceRequirement,
    RunId,
    StageKind,
    StageName,
    StageStatus,
)
from distillery.core.planner import PlannerSettings, PlanningError, make_plan
from distillery.core.run import (
    ActiveRuns,
    NothingToResumeError,
    Plan,
    RunRepository,
    StageGraph,
    StageSpec,
)
from distillery.core.service import AnotherRunActiveError, RunService, RunView
from distillery.core.stages import builtin_programs
from distillery.core.testing import FakeBackend, InMemoryStore, ManualClock
from distillery.core.watch import RunWatcher

T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)
FIRST, SECOND = StageName("first"), StageName("second")


def _offer(offer_id: str, price: str, gpus: int = 0) -> Offer:
    return Offer(
        backend="fake",
        offer_id=offer_id,
        gpu_type="L4" if gpus else None,
        gpu_count=gpus,
        gpu_memory_gb=24 if gpus else 0,
        price_per_hour=Decimal(price),
        interruptible=True,
    )


def _graph(**first: float) -> StageGraph:
    return StageGraph(
        stages=(
            StageSpec(name=FIRST, kind=StageKind.NOOP, params={"steps": 360, **first}),
            StageSpec(name=SECOND, kind=StageKind.NOOP, needs=(FIRST,)),
        )
    )


@pytest.fixture
def backend() -> FakeBackend:
    backend = FakeBackend()
    backend.add_offer(_offer("dear", "0.50"))
    backend.add_offer(_offer("cheap", "0.20"))
    return backend


def test_plan_prices_each_stage_at_the_cheapest_offer(backend: FakeBackend) -> None:
    plan = make_plan(
        _graph(step_seconds=10),
        run_id=RunId("r1"),
        image="img",
        backend=backend,
        programs=builtin_programs(),
        settings=PlannerSettings(boot_overhead=timedelta(minutes=0)),
        clock=ManualClock(T0),
    )
    first = plan.placements[FIRST]
    assert first.offer.offer_id == "cheap"
    assert first.estimated_duration == timedelta(hours=1)
    assert first.estimated_cost_usd == Decimal("0.2000")
    assert first.max_price_per_hour == Decimal("0.2200")
    assert plan.estimated_cost_usd == Decimal("0.2000")
    assert plan.created_at == T0


def test_plan_errors_before_spending(backend: FakeBackend) -> None:
    with pytest.raises(PlanningError, match="invalid params"):
        make_plan(
            _graph(steps=0),
            run_id=RunId("r1"),
            image="i",
            backend=backend,
            programs=builtin_programs(),
        )
    gpu = StageGraph(
        stages=(
            StageSpec(name=FIRST, kind=StageKind.NOOP, resources=ResourceRequirement(gpu_count=1)),
        )
    )
    with pytest.raises(PlanningError, match="no fake offer"):
        make_plan(gpu, run_id=RunId("r1"), image="i", backend=backend, programs=builtin_programs())
    with pytest.raises(PlanningError, match="no program"):
        make_plan(_graph(), run_id=RunId("r1"), image="i", backend=backend, programs={})


def test_plan_must_place_every_stage(plan: Plan) -> None:
    with pytest.raises(ValueError, match="every stage"):
        Plan.model_validate({**plan.model_dump(), "placements": {}})


def test_watcher_never_provisions_above_the_cap(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=builtin_programs(), clock=ManualClock(T0))
    plan = service.plan(_graph(), image="img")
    service.start(plan)
    backend.add_offer(_offer("cheap", "0.30"))  # the price rose above the cap
    RunWatcher(store, backend, programs=builtin_programs()).check_once()
    first = RunRepository(store, plan.run_id).state().stage(FIRST)
    assert first.status is StageStatus.PENDING
    assert first.waiting_since is not None
    assert backend.nodes() == []


def test_start_stop_resume(backend: FakeBackend) -> None:
    store = InMemoryStore()
    clock = ManualClock(T0)
    service = RunService(store, backend, programs=builtin_programs(), clock=clock)
    plan = service.plan(_graph(), image="img")
    assert plan.run_id.startswith("20260101-120000-")
    service.start(plan)
    assert service.active_run() == plan.run_id
    with pytest.raises(AnotherRunActiveError):
        service.start(service.plan(_graph(), image="img"))

    service.stop(plan.run_id)
    RunWatcher(
        store, backend, programs=builtin_programs()
    ).check_once()  # nothing starts; the run ends stopped
    view = service.view(plan.run_id)
    assert view.state.stop_requested
    assert not view.active
    repo = RunRepository(store, plan.run_id)
    assert [e.type for e in repo.events()] == [EventType.RUN_STARTED, EventType.RUN_STOPPED]

    repo.update(
        lambda s: s.with_stage(
            FIRST, s.stage(FIRST).model_copy(update={"status": StageStatus.STOPPED_USER})
        )
    )
    state = service.resume(plan.run_id)
    assert not state.stop_requested
    assert state.stage(FIRST).status is StageStatus.PENDING
    assert service.active_run() == plan.run_id
    service.stop(plan.run_id)
    service.resume(plan.run_id)  # a bare stop request is enough to resume
    with pytest.raises(NothingToResumeError):
        service.resume(plan.run_id)


def test_gc_terminates_orphans(backend: FakeBackend) -> None:
    store = InMemoryStore()
    tags = NodeTags(run_id=RunId("gone"), stage=FIRST, attempt_id=AttemptId("a1"))
    node = backend.provision(
        _offer("cheap", "0.20"), NodeLaunch(image="i", command=("x",), tags=tags)
    )
    assert RunService(store, backend, programs=builtin_programs()).gc() == [node]
    assert backend.nodes() == []
    assert ActiveRuns(store).list() == []


def test_wait_reports_each_change_and_polls_until_the_run_settles(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=builtin_programs())
    plan = service.plan(_graph(), image="img")
    service.start(plan)
    service.stop(plan.run_id)
    watcher = RunWatcher(store, backend, programs=builtin_programs())
    changes: list[RunView] = []
    polls: list[RunView] = []

    def on_poll(view: RunView) -> None:
        polls.append(view)
        watcher.check_once()  # settles the stopped run

    view = service.wait(plan.run_id, poll=0, on_change=changes.append, on_poll=on_poll)
    assert not view.active
    assert [v.active for v in polls] == [True]
    assert changes == [*polls, view]
