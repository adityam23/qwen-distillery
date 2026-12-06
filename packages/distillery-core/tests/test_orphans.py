from decimal import Decimal

from distillery.core.api import (
    AttemptId,
    NodeHandle,
    RunId,
    StageName,
)
from distillery.core.run import AttemptNode, Plan, RunRepository, find_orphans, terminate_orphans
from distillery.core.testing import (
    FIRST,
    SECOND,
    T0,
    FakeBackend,
    InMemoryStore,
    ManualClock,
    gpu_offer,
    lose_attempt,
    node_launch,
    start_attempt,
)

OFFER = gpu_offer()


def _node(backend: FakeBackend, run: str, stage: StageName, attempt: str) -> NodeHandle:
    return backend.provision(OFFER, node_launch(RunId(run), stage, attempt))


def test_only_nodes_of_live_attempts_are_kept(plan: Plan) -> None:
    clock = ManualClock()
    store = InMemoryStore(clock)
    backend = FakeBackend()
    backend.add_offer(OFFER, stock=10)
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    start_attempt(repo, FIRST, "a1")
    starting = _node(backend, "r1", FIRST, "a1")  # provisioned, not yet recorded

    unknown_run = _node(backend, "gone", FIRST, "a1")
    unknown_stage = _node(backend, "r1", StageName("other"), "a1")
    old_attempt = _node(backend, "r1", FIRST, "a0")
    never_started = _node(backend, "r1", SECOND, "a1")
    assert _ids(find_orphans(store, backend)) == _ids(
        [unknown_run, unknown_stage, old_attempt, never_started]
    )

    recorded = AttemptNode(handle=starting, price_per_hour=Decimal("0.10"))
    repo.update(lambda s: s.with_node(FIRST, attempt_id=AttemptId("a1"), node=recorded))
    duplicate = _node(backend, "r1", FIRST, "a1")
    assert duplicate in find_orphans(store, backend)
    assert starting not in find_orphans(store, backend)

    lose_attempt(repo, FIRST, "a1")
    assert starting not in find_orphans(store, backend)  # the watcher releases it

    repo.update(lambda s: s.release_node(FIRST, attempt_id=AttemptId("a1")))
    orphans = terminate_orphans(store, backend)
    assert starting in orphans
    assert backend.nodes() == []


def test_the_node_of_an_attempt_that_ended_before_it_was_recorded_is_an_orphan(
    plan: Plan,
) -> None:
    store = InMemoryStore()
    backend = FakeBackend()
    backend.add_offer(OFFER)
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    start_attempt(repo, FIRST, "a1")
    late = _node(backend, "r1", FIRST, "a1")  # created although provisioning reported failure
    repo.update(
        lambda s: s.retract_attempt(FIRST, attempt_id=AttemptId("a1"), now=T0, reason="timed out")
    )
    assert find_orphans(store, backend) == [late]


def _ids(nodes: list[NodeHandle]) -> list[str]:
    return sorted(n.node_id for n in nodes)
