"""RunpodBackend against the in-process Runpod stand-in of ``runpod.testing``."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import SecretStr

from distillery.backends.runpod import PLUGIN, RunpodBackend
from distillery.backends.runpod.lifetime import LIFETIME_COMMAND
from distillery.backends.runpod.naming import parse_pod_name, pod_name
from distillery.backends.runpod.rest import GpuPodShape, RunpodApiError
from distillery.backends.runpod.testing import FakeRunpod
from distillery.core.api import (
    Backend,
    LaunchRejectedError,
    NoCapacityError,
    NodeLaunch,
    NodeStatus,
    Offer,
    PluginGroup,
    ResourceRequirement,
    StageName,
)
from distillery.core.testing import NO_GPU, ONE_GPU, check_entry_point, gpu_offer, node_tags
from distillery.core.testing.contracts import BackendContract

TAGS = node_tags(stage=StageName("train"), attempt="a1b2")
LAUNCH = NodeLaunch(
    image="ghcr.io/x/node@sha256:1",
    command=("distillery-supervisor", "--run", "r1", "--stage", "two words"),
    env={"DISTILLERY_BOOTSTRAP": "x"},
    tags=TAGS,
)
DEADLINE = datetime(2026, 1, 1, 12, tzinfo=UTC)


class TestRunpodContract(BackendContract):
    @pytest.fixture
    def backend(self, fake_backend: RunpodBackend) -> Backend:
        return fake_backend

    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return ONE_GPU


class TestRunpodContractOnCpu(TestRunpodContract):
    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return NO_GPU


class TestRunpodContractWhenTheCheapestCannotBePlaced(TestRunpodContract):
    @pytest.fixture
    def backend(self, fake_backend: RunpodBackend, runpod: FakeRunpod) -> Backend:
        runpod.unplaceable = {"NVIDIA RTX A4000"}
        return fake_backend


def _cloud(offer: Offer) -> str:
    return GpuPodShape.model_validate_json(offer.offer_id).host.cloud.value


def test_offers_are_on_demand_in_stock_cheapest_first_community_before_secure(
    fake_backend: RunpodBackend,
) -> None:
    offers = fake_backend.offers(ResourceRequirement(gpu_count=2))
    assert [(o.gpu_type, _cloud(o), o.price_per_hour) for o in offers] == [
        ("NVIDIA RTX A4000", "COMMUNITY", Decimal("0.34")),
        ("NVIDIA RTX A4000", "SECURE", Decimal("0.34")),
        ("NVIDIA GeForce RTX 4090", "COMMUNITY", Decimal("0.68")),
        ("NVIDIA H100 80GB HBM3", "SECURE", Decimal("5.38")),
    ]
    assert not any(o.interruptible for o in offers)
    assert all(o.gpu_count == 2 for o in offers)


def test_offers_at_the_same_price_put_more_stock_first(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    runpod.catalog["COMMUNITY"][0]["availability"] = "LOW"
    offers = fake_backend.offers(ResourceRequirement(gpu_count=2))
    assert [_cloud(o) for o in offers[:2]] == ["SECURE", "COMMUNITY"]


def test_offers_skip_gpus_that_cannot_hold_the_count(fake_backend: RunpodBackend) -> None:
    single = {o.gpu_type for o in fake_backend.offers(ONE_GPU)}
    double = {o.gpu_type for o in fake_backend.offers(ResourceRequirement(gpu_count=2))}
    assert "NVIDIA B200" in single
    assert "NVIDIA B200" not in double


@pytest.mark.parametrize(
    ("min_cuda_version", "cuda_query"), [(None, {}), ("12.8", {"minCudaVersion": "12.8"})]
)
def test_offers_ask_the_catalog_for_host_floors_per_gpu(
    fake_backend: RunpodBackend,
    runpod: FakeRunpod,
    min_cuda_version: str | None,
    cuda_query: dict[str, str],
) -> None:
    """The clouds are asked at once, so their queries arrive in either order."""
    fake_backend.offers(
        ResourceRequirement(
            gpu_count=2, min_vcpus=7, min_memory_gb=33, min_cuda_version=min_cuda_version
        )
    )
    assert sorted(runpod.catalog_queries, key=lambda q: q["cloud"]) == [
        {
            "include": "AVAILABILITY",
            "product": "POD",
            "cloud": cloud,
            "count": "2",
            "minVcpuCountPerGpu": "4",
            "minRamPerGpu": "17",
            **cuda_query,
        }
        for cloud in ("COMMUNITY", "SECURE")
    ]


def test_offers_filter_by_memory_and_pinned_types(fake_backend: RunpodBackend) -> None:
    big = fake_backend.offers(ResourceRequirement(gpu_count=1, min_gpu_memory_gb=80))
    assert {o.gpu_type for o in big} == {"NVIDIA H100 80GB HBM3", "NVIDIA B200"}
    pinned = ResourceRequirement(gpu_count=1, gpu_types=frozenset({"NVIDIA H100 80GB HBM3"}))
    assert [o.gpu_type for o in fake_backend.offers(pinned)] == ["NVIDIA H100 80GB HBM3"]


def test_stages_without_gpus_get_cpu_offers_in_stock_cheapest_first(
    fake_backend: RunpodBackend,
) -> None:
    offers = fake_backend.offers(NO_GPU)
    assert [(o.gpu_type, o.gpu_count, o.price_per_hour) for o in offers] == [
        (None, 0, Decimal("0.06")),
        (None, 0, Decimal("0.08")),
    ]


@pytest.mark.parametrize(
    ("requirement", "cpu_type", "vcpus"),
    [
        (ResourceRequirement(gpu_count=0, min_vcpus=3), "cpu3c", 4),
        (ResourceRequirement(gpu_count=0, min_memory_gb=20), "cpu3g", 8),
        (ResourceRequirement(gpu_count=0, disk_gb=90), "cpu3c", 16),
    ],
    ids=["vcpus", "memory", "disk"],
)
def test_cpu_offers_take_the_fewest_vcpus_that_fit_as_a_power_of_two(
    fake_backend: RunpodBackend, requirement: ResourceRequirement, cpu_type: str, vcpus: int
) -> None:
    cheapest = fake_backend.offers(requirement)[0]
    assert cheapest.offer_id == (
        f'{{"kind":"cpu","cpu_type":"{cpu_type}","vcpus":{vcpus},"disk_gb":{requirement.disk_gb}}}'
    )


def test_cpu_types_too_small_for_the_requirement_are_skipped(fake_backend: RunpodBackend) -> None:
    requirement = ResourceRequirement(gpu_count=0, min_memory_gb=100)
    assert [o.offer_id for o in fake_backend.offers(requirement)] == [
        '{"kind":"cpu","cpu_type":"cpu3g","vcpus":32,"disk_gb":10}'
    ]


def test_provision_creates_a_cpu_pod_on_secure_cloud(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    fake_backend.provision(fake_backend.offers(NO_GPU)[0], LAUNCH)
    (body,) = runpod.created
    assert (body["cloud"], body["cpu"], body["disk"]) == (
        "SECURE",
        {"id": "cpu3c", "vcpuCount": 2},
        10,
    )
    assert "gpu" not in body


def test_an_offer_id_from_before_cpu_pods_still_provisions(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    offer = fake_backend.offers(ONE_GPU)[0]
    legacy = offer.offer_id.replace('"kind":"gpu",', "")
    fake_backend.provision(offer.model_copy(update={"offer_id": legacy}), LAUNCH)
    assert runpod.created[0]["gpu"]["id"] == "NVIDIA RTX A4000"


def test_provision_creates_a_named_pod_for_the_offer(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    requirement = ResourceRequirement(
        gpu_count=2, min_vcpus=8, min_memory_gb=32, disk_gb=40, min_cuda_version="12.8"
    )
    offer = fake_backend.offers(requirement)[2]
    node = fake_backend.provision(offer, LAUNCH)
    (body,) = runpod.created
    assert body == {
        "name": "distillery.r1.train.a1b2",
        "image": "ghcr.io/x/node@sha256:1",
        "cmd": ["distillery-supervisor", "--run", "r1", "--stage", "two words"],
        "env": {"DISTILLERY_BOOTSTRAP": "x"},
        "cloud": "COMMUNITY",
        "gpu": {
            "id": "NVIDIA GeForce RTX 4090",
            "count": 2,
            "minVcpuCountPerGpu": 4,
            "minRamPerGpu": 16,
            "minCudaVersion": "12.8",
        },
        "disk": 40,
        "startSsh": False,
    }
    assert node.tags == TAGS
    assert runpod.pods[node.node_id]["name"] == body["name"]


def test_provision_that_runpod_cannot_place_raises_no_capacity(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    runpod.unplaceable = {"NVIDIA RTX A4000"}
    with pytest.raises(NoCapacityError, match="RTX A4000 in COMMUNITY: There are no longer"):
        fake_backend.provision(fake_backend.offers(ONE_GPU)[0], LAUNCH)


def test_provision_on_a_pool_the_account_cannot_use_raises_no_capacity(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    offer = fake_backend.offers(ONE_GPU)[0]
    runpod.failure = 403
    with pytest.raises(NoCapacityError, match="RTX A4000 in COMMUNITY: upstream trouble"):
        fake_backend.provision(offer, LAUNCH)


def test_provision_refuses_foreign_offers(fake_backend: RunpodBackend) -> None:
    offer = gpu_offer().model_copy(update={"backend": "other"})
    with pytest.raises(RunpodApiError, match="not a runpod offer"):
        fake_backend.provision(offer, LAUNCH)


@pytest.mark.parametrize(
    ("pod_status", "expected"),
    [
        ("PROVISIONING", NodeStatus.PENDING),
        ("STARTING", NodeStatus.PENDING),
        ("RUNNING", NodeStatus.RUNNING),
        ("EXITED", NodeStatus.STOPPED),
        ("ERROR", NodeStatus.FAILED),
        ("TERMINATED", NodeStatus.TERMINATED),
    ],
)
def test_status_maps_pod_status(
    fake_backend: RunpodBackend, runpod: FakeRunpod, pod_status: str, expected: NodeStatus
) -> None:
    node = fake_backend.provision(fake_backend.offers(ONE_GPU)[0], LAUNCH)
    runpod.pods[node.node_id]["status"] = pod_status
    assert fake_backend.status(node) is expected


def test_a_pod_deleted_behind_our_back_is_terminated(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    node = fake_backend.provision(fake_backend.offers(ONE_GPU)[0], LAUNCH)
    del runpod.pods[node.node_id]
    assert fake_backend.status(node) is NodeStatus.TERMINATED


def test_nodes_skip_foreign_and_terminated_pods_across_pages(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    runpod.pods["mine"] = {"id": "mine", "name": "jupyter", "status": "RUNNING"}
    runpod.pods["gone"] = {"id": "gone", "name": pod_name(TAGS), "status": "TERMINATED"}
    nodes = [fake_backend.provision(fake_backend.offers(ONE_GPU)[0], LAUNCH) for _ in range(3)]
    assert fake_backend.nodes() == nodes


def test_http_errors_raise_runpod_api_errors(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    offer = fake_backend.offers(ONE_GPU)[0]
    node = fake_backend.provision(offer, LAUNCH)
    runpod.failure = 500
    with pytest.raises(RunpodApiError, match="GET /v2/catalog/gpus: 500 upstream trouble"):
        fake_backend.offers(ONE_GPU)
    with pytest.raises(RunpodApiError, match="POST /v2/pods: 500"):
        fake_backend.provision(offer, LAUNCH)
    with pytest.raises(RunpodApiError, match=r"GET /v2/pods/.*: 500"):
        fake_backend.status(node)
    with pytest.raises(RunpodApiError, match="DELETE"):
        fake_backend.terminate(node)
    with pytest.raises(RunpodApiError, match="GET /v2/pods: 500"):
        fake_backend.nodes()


def test_requests_without_a_reply_raise_runpod_api_errors(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    runpod.unreachable = True
    with pytest.raises(RunpodApiError, match="GET /catalog/gpus: unreachable"):
        fake_backend.offers(ONE_GPU)


@pytest.mark.parametrize("status", [400, 401, 402, 409, 413, 422])
def test_account_and_request_errors_reject_the_launch(
    fake_backend: RunpodBackend, runpod: FakeRunpod, status: int
) -> None:
    offer = fake_backend.offers(ONE_GPU)[0]
    runpod.failure = status
    with pytest.raises(LaunchRejectedError, match=f"POST /v2/pods: {status} upstream trouble"):
        fake_backend.provision(offer, LAUNCH)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_passing_errors_are_neither_capacity_nor_rejection(
    fake_backend: RunpodBackend, runpod: FakeRunpod, status: int
) -> None:
    offer = fake_backend.offers(ONE_GPU)[0]
    runpod.failure = status
    with pytest.raises(RunpodApiError) as raised:
        fake_backend.provision(offer, LAUNCH)
    assert not isinstance(raised.value, LaunchRejectedError | NoCapacityError)


@pytest.mark.parametrize(
    "name",
    ["jupyter", "distillery.r1.train", "distillery.r1.train.a1b2.spot", "distillery.r.1.a.b"],
)
def test_foreign_pod_names_do_not_parse(name: str) -> None:
    assert parse_pod_name(name) is None


def test_provision_pulls_with_the_configured_registry_credential(runpod: FakeRunpod) -> None:
    backend = runpod.backend(registry="cred1")
    backend.provision(backend.offers(ONE_GPU)[0], LAUNCH)
    (body,) = runpod.created
    assert body["registry"] == "cred1"


def test_pod_names_round_trip() -> None:
    assert parse_pod_name(pod_name(TAGS)) == TAGS


def test_the_runpod_entry_point_builds_a_backend() -> None:
    check_entry_point(PluginGroup.BACKENDS, "runpod", PLUGIN, {"api_key": "k"})


def test_provision_passes_secrets_in_the_env_and_guards_the_lifetime(
    fake_backend: RunpodBackend, runpod: FakeRunpod
) -> None:
    launch = LAUNCH.model_copy(
        update={
            "secret_env": {"AWS_SECRET_ACCESS_KEY": SecretStr("s3cret")},
            "deadline": DEADLINE,
        }
    )
    fake_backend.provision(fake_backend.offers(ONE_GPU)[0], launch)
    (body,) = runpod.created
    assert body["env"] == {"DISTILLERY_BOOTSTRAP": "x", "AWS_SECRET_ACCESS_KEY": "s3cret"}
    assert body["cmd"] == [LIFETIME_COMMAND, "--until", DEADLINE.isoformat(), "--", *LAUNCH.command]
