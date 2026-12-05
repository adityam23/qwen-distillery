from decimal import Decimal

import pytest

from distillery.core.api import (
    AttemptId,
    Backend,
    BackendError,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    NodeTags,
    Offer,
    ResourceRequirement,
    RunId,
    StageKey,
)
from distillery.core.testing import FakeBackend
from distillery.core.testing.contracts import BackendContract


def _offer(
    offer_id: str, gpu_type: str | None, price: str, *, gpu_count: int = 1, memory: int = 24
) -> Offer:
    return Offer(
        backend="fake",
        offer_id=offer_id,
        gpu_type=gpu_type,
        gpu_count=gpu_count,
        gpu_memory_gb=memory if gpu_type else 0,
        price_per_hour=Decimal(price),
        interruptible=True,
    )


def _launch(run: str = "r1") -> NodeLaunch:
    return NodeLaunch(
        image="img",
        command=("true",),
        tags=NodeTags(run_id=RunId(run), stage_key=StageKey("s"), attempt_id=AttemptId("1")),
    )


class RecordingLauncher:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def start(self, node: NodeHandle, launch: NodeLaunch) -> None:
        self.events.append(("start", f"{node.node_id}:{launch.image}"))

    def stop(self, node: NodeHandle) -> None:
        self.events.append(("stop", node.node_id))


class TestFakeBackend(BackendContract):
    @pytest.fixture
    def backend(self) -> Backend:
        fake = FakeBackend()
        fake.add_offer(_offer("4090", "RTX 4090", "0.34"), stock=5)
        fake.add_offer(_offer("a2000", "RTX A2000", "0.12"), stock=5)
        fake.add_offer(_offer("small", "RTX A2000", "0.05", memory=6), stock=5)
        return fake

    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return ResourceRequirement(gpu_count=1, min_gpu_memory_gb=12)


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


def test_offers_filter_by_count_memory_and_pinned_types(fake: FakeBackend) -> None:
    fake.add_offer(_offer("one", "A", "1"))
    fake.add_offer(_offer("two", "B", "1", gpu_count=2))
    fake.add_offer(_offer("small", "C", "1", memory=8))
    fake.add_offer(_offer("cpu", None, "0.1", gpu_count=0))
    req = ResourceRequirement(gpu_count=1, min_gpu_memory_gb=16)
    assert [o.offer_id for o in fake.offers(req)] == ["one"]
    pinned = req.model_copy(update={"gpu_types": frozenset({"Z"})})
    assert fake.offers(pinned) == []
    assert [o.offer_id for o in fake.offers(ResourceRequirement(gpu_count=0))] == ["cpu"]


def test_stock_runs_out_and_returns_on_terminate(fake: FakeBackend) -> None:
    offer = _offer("one", "A", "1")
    fake.add_offer(offer, stock=1)
    node = fake.provision(offer, _launch())
    assert fake.offers(ResourceRequirement(gpu_count=1)) == []
    with pytest.raises(NoCapacityError):
        fake.provision(offer, _launch())
    fake.terminate(node)
    assert fake.offers(ResourceRequirement(gpu_count=1)) == [offer]


def test_preempt_stops_workload_and_keeps_node_listed(fake: FakeBackend) -> None:
    launcher = RecordingLauncher()
    fake = FakeBackend(launcher=launcher)
    offer = _offer("one", "A", "1")
    fake.add_offer(offer)
    node = fake.provision(offer, _launch())
    fake.preempt(node)
    fake.preempt(node)
    assert fake.status(node) is NodeStatus.PREEMPTED
    assert fake.nodes() == [node]
    fake.terminate(node)
    assert launcher.events == [("start", f"{node.node_id}:img"), ("stop", node.node_id)]
    assert fake.nodes() == []


def test_unknown_node_reads_as_terminated(fake: FakeBackend) -> None:
    ghost = NodeHandle(backend="fake", node_id="ghost", tags=_launch().tags)
    assert fake.status(ghost) is NodeStatus.TERMINATED
    fake.terminate(ghost)


def test_rejects_foreign_and_unknown_offers(fake: FakeBackend) -> None:
    with pytest.raises(ValueError, match="backend"):
        fake.add_offer(_offer("x", "A", "1").model_copy(update={"backend": "other"}))
    with pytest.raises(BackendError, match="unknown offer"):
        fake.provision(_offer("x", "A", "1"), _launch())
