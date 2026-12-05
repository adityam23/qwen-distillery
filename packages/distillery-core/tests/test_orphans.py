from decimal import Decimal

from distillery.core.api import (
    AttemptId,
    NodeHandle,
    NodeLaunch,
    NodeTags,
    Offer,
    RunId,
    StageKey,
    StageName,
    StageStatus,
)
from distillery.core.run import Plan, RunRepository, find_orphans, terminate_orphans
from distillery.core.testing import FakeBackend, InMemoryStore, ManualClock

FIRST, SECOND = StageName("first"), StageName("second")
OFFER = Offer(
    backend="fake",
    offer_id="cpu",
    gpu_type=None,
    gpu_count=0,
    gpu_memory_gb=0,
    price_per_hour=Decimal("0.1"),
    interruptible=True,
)


def _node(backend: FakeBackend, run: str, stage: StageName, attempt: str) -> NodeHandle:
    tags = NodeTags(run_id=RunId(run), stage=stage, attempt_id=AttemptId(attempt))
    return backend.provision(OFFER, NodeLaunch(image="i", command=("x",), tags=tags))


def test_only_nodes_of_live_attempts_are_kept(plan: Plan) -> None:
    clock = ManualClock()
    store = InMemoryStore(clock)
    backend = FakeBackend()
    backend.add_offer(OFFER, stock=10)
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    now = clock()
    repo.update(
        lambda s: s.start_attempt(
            FIRST, attempt_id=AttemptId("a1"), stage_key=StageKey("k"), now=now
        )
    )
    starting = _node(backend, "r1", FIRST, "a1")  # provisioned, not yet recorded

    unknown_run = _node(backend, "gone", FIRST, "a1")
    unknown_stage = _node(backend, "r1", StageName("other"), "a1")
    old_attempt = _node(backend, "r1", FIRST, "a0")
    never_started = _node(backend, "r1", SECOND, "a1")
    assert _ids(find_orphans(store, backend)) == _ids(
        [unknown_run, unknown_stage, old_attempt, never_started]
    )

    repo.update(lambda s: s.with_node(FIRST, attempt_id=AttemptId("a1"), node=starting))
    duplicate = _node(backend, "r1", FIRST, "a1")
    assert duplicate in find_orphans(store, backend)
    assert starting not in find_orphans(store, backend)

    repo.update(
        lambda s: s.requeue_lost(
            FIRST, attempt_id=AttemptId("a1"), outcome=StageStatus.FAILED, now=now, reason="lost"
        )
    )
    orphans = terminate_orphans(store, backend)
    assert starting in orphans
    assert backend.nodes() == []


def _ids(nodes: list[NodeHandle]) -> list[str]:
    return sorted(n.node_id for n in nodes)
