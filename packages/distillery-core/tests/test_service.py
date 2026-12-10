import dataclasses
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import JsonValue

from distillery.core import watch
from distillery.core.api import (
    NO_INPUTS,
    BackendCapabilities,
    EventType,
    ResourceRequirement,
    RunId,
    RunOutcome,
    StageKind,
    StageStatus,
)
from distillery.core.api.program import StagePrograms
from distillery.core.notify import EventRelay
from distillery.core.planner import PlannerSettings, PlanningError, make_plan
from distillery.core.plugins import load_programs
from distillery.core.run import (
    ActiveRuns,
    AnotherRunActiveError,
    NodeImageOf,
    NothingToResumeError,
    Plan,
    RunRepository,
    RunState,
    StageGraph,
    StageSpec,
)
from distillery.core.service import RunService, RunView
from distillery.core.stages import noop
from distillery.core.testing import (
    FIRST,
    IMAGE,
    FakeBackend,
    InMemoryStore,
    ManualClock,
    gpu_offer,
    no_node_images,
    node_images,
    node_launch,
    noop_graph,
)
from distillery.core.watch import RunWatcher

T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def _graph(**first: JsonValue) -> StageGraph:
    return noop_graph({"steps": 360, **first})


@pytest.fixture
def backend() -> FakeBackend:
    backend = FakeBackend()
    backend.add_offer(gpu_offer("dear", "0.50"))
    backend.add_offer(gpu_offer("cheap", "0.20"))
    return backend


def _make_plan(
    graph: StageGraph,
    backend: FakeBackend,
    *,
    images: NodeImageOf | None = None,
    programs: StagePrograms | None = None,
    settings: PlannerSettings | None = None,
) -> Plan:
    return make_plan(
        graph,
        run_id=RunId("r1"),
        images=images or node_images(),
        backend=backend,
        programs=load_programs() if programs is None else programs,
        settings=settings,
        clock=ManualClock(T0),
    )


def test_plan_prices_each_stage_at_the_cheapestgpu_offer(backend: FakeBackend) -> None:
    settings = PlannerSettings(boot_overhead=timedelta(minutes=0))
    plan = _make_plan(_graph(step_seconds=10), backend, settings=settings)
    first = plan.placements[FIRST]
    assert first.offer.offer_id == "cheap"
    assert first.image == IMAGE
    assert first.estimated_duration == timedelta(hours=1)
    assert first.estimated_cost_usd == Decimal("0.2000")
    assert first.max_price_per_hour == Decimal("0.2200")
    assert plan.estimated_cost_usd == Decimal("0.2000")
    assert plan.created_at == T0


def test_plan_errors_before_spending(backend: FakeBackend) -> None:
    with pytest.raises(PlanningError, match="invalid params"):
        _make_plan(_graph(steps=0), backend)
    with pytest.raises(PlanningError, match=r"secret values in params token; .*secret://NAME"):
        _make_plan(_graph(token="hf_" + "x" * 24), backend)
    gpu = StageGraph(
        stages=(
            StageSpec(name=FIRST, kind=StageKind.NOOP, resources=ResourceRequirement(gpu_count=2)),
        )
    )
    with pytest.raises(PlanningError, match="no fake offer"):
        _make_plan(gpu, backend)
    with pytest.raises(PlanningError, match="no program"):
        _make_plan(_graph(), backend, programs={})
    with pytest.raises(PlanningError, match=r"set node\.image or node\.images\.noop"):
        _make_plan(_graph(), backend, images=no_node_images)
    no_inputs = {StageKind.NOOP: dataclasses.replace(noop.PROGRAM, inputs=NO_INPUTS)}
    with pytest.raises(PlanningError, match=r"'second' cannot run: needs 1 stages; .* at most 0"):
        _make_plan(_graph(), backend, programs=no_inputs)


@pytest.mark.parametrize(
    ("stage_floor", "image_floor", "expected"),
    [
        (None, None, None),
        (None, "12.8", "12.8"),
        ("12.10", "12.8", "12.10"),
        ("11.8", "12.4", "12.4"),
    ],
)
def test_plan_asks_for_the_higher_cuda_floor_of_stage_and_image(
    backend: FakeBackend, stage_floor: str | None, image_floor: str | None, expected: str | None
) -> None:
    resources = ResourceRequirement(gpu_count=1, min_cuda_version=stage_floor)
    graph = StageGraph(stages=(StageSpec(name=FIRST, kind=StageKind.NOOP, resources=resources),))
    plan = _make_plan(graph, backend, images=node_images(min_cuda_version=image_floor))
    [stage] = plan.graph.stages
    assert stage.resources.min_cuda_version == expected


def test_plan_refuses_a_stage_longer_than_a_node_may_run() -> None:
    capabilities = BackendCapabilities(joins_mesh=True, max_session=timedelta(minutes=30))
    backend = FakeBackend(capabilities=capabilities)
    backend.add_offer(gpu_offer("cheap", "0.20"))
    with pytest.raises(PlanningError, match=r"needs about 1:05:00, longer than a fake node"):
        _make_plan(_graph(step_seconds=10), backend)


def test_plan_must_place_every_stage(plan: Plan) -> None:
    with pytest.raises(ValueError, match="every stage"):
        Plan.model_validate({**plan.model_dump(), "placements": {}})


def test_watcher_never_provisions_above_the_cap(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=load_programs(), clock=ManualClock(T0))
    plan = service.plan(_graph(), images=node_images())
    service.start(plan)
    backend.add_offer(gpu_offer("cheap", "0.30"))
    RunWatcher(store, backend, programs=load_programs()).check_once()
    first = RunRepository(store, plan.run_id).state().stage(FIRST)
    assert first.status is StageStatus.PENDING
    assert first.waiting_since is not None
    assert backend.nodes() == []


def test_start_stop_resume(backend: FakeBackend) -> None:
    store = InMemoryStore()
    clock = ManualClock(T0)
    service = RunService(store, backend, programs=load_programs(), clock=clock)
    plan = service.plan(_graph(), images=node_images())
    assert plan.run_id.startswith("20260101-120000-")
    service.start(plan)
    assert service.active_run() == plan.run_id
    with pytest.raises(AnotherRunActiveError):
        service.start(service.plan(_graph(), images=node_images()))

    service.stop(plan.run_id)
    RunWatcher(store, backend, programs=load_programs()).check_once()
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
    resumed = service.resume(plan.run_id)
    assert service.resume(plan.run_id) == resumed


def test_resume_of_a_settled_run_with_nothing_to_resume_is_refused(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=load_programs())
    plan = service.plan(_graph(), images=node_images())
    service.start(plan)
    RunRepository(store, plan.run_id).update(
        lambda s: s.with_stage(
            FIRST, s.stage(FIRST).model_copy(update={"status": StageStatus.SUCCEEDED})
        ).settle(RunOutcome.SUCCEEDED)
    )
    with pytest.raises(NothingToResumeError):
        service.resume(plan.run_id)


def test_a_resume_that_crashed_before_marking_the_run_is_repeated(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=load_programs())
    plan = service.plan(_graph(), images=node_images())
    service.start(plan)
    service.stop(plan.run_id)
    RunWatcher(store, backend, programs=load_programs()).check_once()
    RunRepository(store, plan.run_id).update(RunState.resume)
    assert not service.view(plan.run_id).active

    state = service.resume(plan.run_id)
    assert (state.outcome, state.generation) == (None, 1)
    assert service.view(plan.run_id).active


def _stopped_run(store: InMemoryStore, backend: FakeBackend) -> tuple[RunService, RunId]:
    service = RunService(store, backend, programs=load_programs())
    plan = service.plan(_graph(), images=node_images())
    service.start(plan)
    service.stop(plan.run_id)
    return service, plan.run_id


def test_a_run_resumed_while_the_watcher_settles_it_is_not_settled(
    backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = InMemoryStore()
    service, run_id = _stopped_run(store, backend)
    final_outcome = watch._final_outcome  # pyright: ignore[reportPrivateUsage]

    def resumed_meanwhile(plan: Plan, state: RunState) -> RunOutcome | None:
        monkeypatch.setattr(watch, "_final_outcome", final_outcome)
        service.resume(run_id)
        return final_outcome(plan, state)

    monkeypatch.setattr(watch, "_final_outcome", resumed_meanwhile)
    RunWatcher(store, backend, programs=load_programs()).check_once()
    view = service.view(run_id)
    assert (view.state.outcome, view.state.generation, view.active) == (None, 1, True)
    assert EventType.RUN_STOPPED not in [e.type for e in RunRepository(store, run_id).events()]


def test_a_run_resumed_before_the_watcher_unmarks_it_stays_active(
    backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = InMemoryStore()
    service, run_id = _stopped_run(store, backend)
    relay = EventRelay.relay

    def resumed_meanwhile(self: EventRelay, repo: RunRepository) -> None:
        relay(self, repo)
        service.resume(run_id)

    monkeypatch.setattr(EventRelay, "relay", resumed_meanwhile)
    RunWatcher(store, backend, programs=load_programs()).check_once()
    view = service.view(run_id)
    assert (view.state.outcome, view.state.generation, view.active) == (None, 1, True)


def test_a_refused_resume_changes_nothing(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=load_programs())
    first = service.plan(_graph(), images=node_images())
    service.start(first)
    service.stop(first.run_id)
    RunWatcher(store, backend, programs=load_programs()).check_once()
    second = service.plan(_graph(), images=node_images())
    service.start(second)

    before = service.view(first.run_id).state
    with pytest.raises(AnotherRunActiveError):
        service.resume(first.run_id)
    assert service.view(first.run_id) == RunView(plan=first, state=before, active=False)


def test_gc_terminates_orphans(backend: FakeBackend) -> None:
    store = InMemoryStore()
    node = backend.provision(gpu_offer("cheap", "0.20"), node_launch(RunId("gone")))
    assert RunService(store, backend, programs=load_programs()).gc() == [node]
    assert backend.nodes() == []
    assert ActiveRuns(store).list() == []


def test_wait_reports_each_change_and_polls_until_the_run_settles(backend: FakeBackend) -> None:
    store = InMemoryStore()
    service = RunService(store, backend, programs=load_programs())
    plan = service.plan(_graph(), images=node_images())
    service.start(plan)
    service.stop(plan.run_id)
    watcher = RunWatcher(store, backend, programs=load_programs())
    changes: list[RunView] = []
    polls: list[RunView] = []

    def on_poll(view: RunView) -> None:
        polls.append(view)
        watcher.check_once()

    view = service.wait(plan.run_id, poll=0, on_change=changes.append, on_poll=on_poll)
    assert not view.active
    assert [v.active for v in polls] == [True]
    assert changes == [*polls, view]
