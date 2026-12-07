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
    ResourceRequirement,
    RunId,
    StageName,
)
from distillery.core.testing import FakeBackend, gpu_offer
from distillery.core.testing.contracts import BackendContract


def _launch(run: str = "r1") -> NodeLaunch:
    return NodeLaunch(
        image="img",
        command=("true",),
        tags=NodeTags(run_id=RunId(run), stage=StageName("s"), attempt_id=AttemptId("1")),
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
        fake.add_offer(gpu_offer("4090", "0.34", gpu_type="RTX 4090"), stock=5)
        fake.add_offer(gpu_offer("a2000", "0.12", gpu_type="RTX A2000"), stock=5)
        fake.add_offer(gpu_offer("small", "0.05", gpu_type="RTX A2000", gpu_memory_gb=6), stock=5)
        return fake

    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return ResourceRequirement(gpu_count=1, min_gpu_memory_gb=12)


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


def test_offers_filter_by_count_memory_and_pinned_types(fake: FakeBackend) -> None:
    fake.add_offer(gpu_offer("one", "1", gpu_type="A"))
    fake.add_offer(gpu_offer("two", "1", gpu_type="B", gpu_count=2))
    fake.add_offer(gpu_offer("small", "1", gpu_type="C", gpu_memory_gb=8))
    req = ResourceRequirement(gpu_count=1, min_gpu_memory_gb=16)
    assert [o.offer_id for o in fake.offers(req)] == ["one"]
    pinned = req.model_copy(update={"gpu_types": frozenset({"Z"})})
    assert fake.offers(pinned) == []
    assert fake.offers(ResourceRequirement(gpu_count=0)) == []


def test_stock_runs_out_and_returns_on_terminate(fake: FakeBackend) -> None:
    offer = gpu_offer("one", "1", gpu_type="A")
    fake.add_offer(offer, stock=1)
    node = fake.provision(offer, _launch())
    assert fake.offers(ResourceRequirement(gpu_count=1)) == []
    with pytest.raises(NoCapacityError):
        fake.provision(offer, _launch())
    fake.terminate(node)
    assert fake.offers(ResourceRequirement(gpu_count=1)) == [offer]


def test_terminate_stops_the_workload_and_forgets_the_node(fake: FakeBackend) -> None:
    launcher = RecordingLauncher()
    fake = FakeBackend(launcher=launcher)
    offer = gpu_offer()
    fake.add_offer(offer)
    node = fake.provision(offer, _launch())
    assert fake.status(node) is NodeStatus.RUNNING
    fake.terminate(node)
    fake.terminate(node)
    assert fake.status(node) is NodeStatus.TERMINATED
    assert launcher.events == [("start", f"{node.node_id}:img"), ("stop", node.node_id)]
    assert fake.nodes() == []


@pytest.mark.parametrize(
    "update", [{"gpu_count": 0, "gpu_type": None, "gpu_memory_gb": 0}, {"interruptible": True}]
)
def test_offers_only_on_demand_gpu_nodes_like_runpod(
    fake: FakeBackend, update: dict[str, object]
) -> None:
    with pytest.raises(ValueError, match="on-demand GPU nodes only"):
        fake.add_offer(gpu_offer().model_copy(update=update))


def test_unknown_node_reads_as_terminated(fake: FakeBackend) -> None:
    ghost = NodeHandle(backend="fake", node_id="ghost", tags=_launch().tags)
    assert fake.status(ghost) is NodeStatus.TERMINATED
    fake.terminate(ghost)


def test_rejects_foreign_and_unknown_offers(fake: FakeBackend) -> None:
    with pytest.raises(ValueError, match="backend"):
        fake.add_offer(gpu_offer("x").model_copy(update={"backend": "other"}))
    with pytest.raises(BackendError, match="unknown offer"):
        fake.provision(gpu_offer("x"), _launch())
