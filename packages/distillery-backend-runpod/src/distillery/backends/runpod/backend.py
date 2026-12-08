"""The ``runpod`` Backend (ADR-0031).

Runpod has retired spot pods, so every offer is an on-demand pod at its list price; the plan's
price cap bounds what a run spends. A stage that needs GPUs gets GPU pods on Community or Secure
Cloud; a stage that needs none gets CPU pods, which Runpod runs on Secure Cloud only (ADR-0043).
An offer's id is the ``PodShape`` its pod is created with, so the create asks for the same
machine, host floors and CUDA version included, that the catalog was read with. Pod names carry
the run, stage and attempt (``naming``).
"""

import math
from concurrent.futures import ThreadPoolExecutor
from typing import Final

from pydantic import TypeAdapter, ValidationError

from distillery.backends.runpod.lifetime import LIFETIME_COMMAND
from distillery.backends.runpod.naming import parse_pod_name, pod_name
from distillery.backends.runpod.rest import (
    Availability,
    Cloud,
    CpuPodShape,
    CpuType,
    GpuPodShape,
    GpuType,
    PodHost,
    PodShape,
    PodSpec,
    PodStatus,
    RestApi,
    RunpodApiError,
)
from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import (
    BackendCapabilities,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    Offer,
    ResourceRequirement,
)

NAME: Final = "runpod"
_CAPABILITIES: Final = BackendCapabilities(joins_mesh=True)
_CLOUDS: Final = (Cloud.COMMUNITY, Cloud.SECURE)
"""In order of preference at the same price."""
_SHAPE: Final = TypeAdapter[PodShape](PodShape)
_STATUS: Final = {
    PodStatus.PROVISIONING: NodeStatus.PENDING,
    PodStatus.STARTING: NodeStatus.PENDING,
    PodStatus.RUNNING: NodeStatus.RUNNING,
    PodStatus.EXITED: NodeStatus.STOPPED,
    PodStatus.ERROR: NodeStatus.FAILED,
    PodStatus.TERMINATED: NodeStatus.TERMINATED,
}


class RunpodBackend:
    def __init__(self, rest: RestApi, *, registry: str | None = None) -> None:
        """``registry`` is the id of the Runpod registry credential pods pull their image
        with, if the image is private."""
        self._rest = rest
        self._registry = registry

    @property
    def name(self) -> str:
        return NAME

    @property
    def capabilities(self) -> BackendCapabilities:
        return _CAPABILITIES

    def offers(self, requirement: ResourceRequirement) -> list[Offer]:
        """An offer for every machine in stock that fits, cheapest first, and at the same price,
        more stock first, so fewer creates fail before one is placed. A stage that needs GPUs
        gets GPU pods, a stage that needs none CPU pods."""
        ranked = (
            self._gpu_offers(requirement)
            if requirement.gpu_count
            else self._cpu_offers(requirement)
        )
        ranked.sort(key=lambda r: (r[0].price_per_hour, -r[1].rank))
        return [offer for offer, _ in ranked]

    def _gpu_offers(self, requirement: ResourceRequirement) -> list[tuple[Offer, Availability]]:
        """One offer per GPU type and cloud. Community comes before Secure at the same price,
        kept by the stable sort in the order of ``_CLOUDS``."""
        count = requirement.gpu_count
        hosts = [
            PodHost(
                cloud=cloud,
                gpu_count=count,
                min_vcpus_per_gpu=math.ceil(requirement.min_vcpus / count),
                min_ram_gb_per_gpu=math.ceil(requirement.min_memory_gb / count),
                min_cuda_version=requirement.min_cuda_version,
            )
            for cloud in _CLOUDS
        ]
        with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
            catalogs = list(pool.map(self._rest.gpu_types, hosts))
        ranked: list[tuple[Offer, Availability]] = []
        for host, catalog in zip(hosts, catalogs, strict=True):
            for gpu in catalog:
                if not (gpu.deployable(host.cloud, count) and _fits(gpu, requirement)):
                    continue
                shape = GpuPodShape(host=host, gpu_type=gpu.id, disk_gb=requirement.disk_gb)
                ranked.append((_gpu_offer(shape, gpu), gpu.availability))
        return ranked

    def _cpu_offers(self, requirement: ResourceRequirement) -> list[tuple[Offer, Availability]]:
        """One offer per CPU type in stock, with the fewest vCPUs that meet the requirement."""
        ranked: list[tuple[Offer, Availability]] = []
        for cpu in self._rest.cpu_types():
            vcpus = _vcpus(cpu, requirement)
            if vcpus is None or cpu.availability is Availability.NONE:
                continue
            shape = CpuPodShape(
                kind="cpu", cpu_type=cpu.id, vcpus=vcpus, disk_gb=requirement.disk_gb
            )
            ranked.append((_cpu_offer(shape, cpu), cpu.availability))
        return ranked

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        pod = self._rest.create_pod(
            PodSpec(
                name=pod_name(launch.tags),
                image=launch.image,
                command=_with_lifetime(launch),
                env=launch.environment(),
                shape=_shape(offer),
                registry=self._registry,
            )
        )
        return NodeHandle(backend=NAME, node_id=pod.id, tags=launch.tags)

    def status(self, node: NodeHandle) -> NodeStatus:
        pod = self._rest.get_pod(node.node_id)
        return NodeStatus.TERMINATED if pod is None else _STATUS[pod.status]

    def terminate(self, node: NodeHandle) -> None:
        self._rest.delete_pod(node.node_id)

    def nodes(self) -> list[NodeHandle]:
        return [
            NodeHandle(backend=NAME, node_id=pod.id, tags=tags)
            for pod in self._rest.pods()
            if pod.status is not PodStatus.TERMINATED
            and (tags := parse_pod_name(pod.name)) is not None
        ]


def create(settings: RunpodSettings) -> RunpodBackend:
    """The backend with its HTTP client, as built by the ``runpod`` entry point."""
    return RunpodBackend(RestApi.connect(settings), registry=settings.registry)


def _with_lifetime(launch: NodeLaunch) -> tuple[str, ...]:
    """The launch command, under the guard that deletes the pod when the command ends or the
    deadline passes."""
    if launch.deadline is None:
        return launch.command
    return (LIFETIME_COMMAND, "--until", launch.deadline.isoformat(), "--", *launch.command)


def _fits(gpu: GpuType, requirement: ResourceRequirement) -> bool:
    return (
        gpu.memory_gb >= requirement.min_gpu_memory_gb
        and (not requirement.gpu_types or gpu.id in requirement.gpu_types)
        and gpu.id not in requirement.excluded_gpu_types
    )


def _vcpus(cpu: CpuType, requirement: ResourceRequirement) -> int | None:
    """The fewest vCPUs, a power of two as Runpod requires, that give ``requirement``'s vCPUs,
    memory and disk on ``cpu``, or ``None`` if ``cpu`` has too few."""
    needed = max(
        cpu.vcpu.min,
        requirement.min_vcpus,
        math.ceil(requirement.min_memory_gb / cpu.ram_gb_per_vcpu),
        math.ceil(requirement.disk_gb / cpu.max_disk_gb_per_vcpu),
    )
    vcpus = 1 << (needed - 1).bit_length()
    return vcpus if vcpus <= cpu.vcpu.max else None


def _cpu_offer(shape: CpuPodShape, cpu: CpuType) -> Offer:
    return Offer(
        backend=NAME,
        offer_id=shape.model_dump_json(),
        gpu_type=None,
        gpu_count=0,
        gpu_memory_gb=0,
        price_per_hour=cpu.price.secure_per_vcpu * shape.vcpus,
        interruptible=False,
    )


def _gpu_offer(shape: GpuPodShape, gpu: GpuType) -> Offer:
    return Offer(
        backend=NAME,
        offer_id=shape.model_dump_json(),
        gpu_type=gpu.id,
        gpu_count=shape.host.gpu_count,
        gpu_memory_gb=gpu.memory_gb,
        price_per_hour=gpu.price.of(shape.host.cloud) * shape.host.gpu_count,
        interruptible=False,
    )


def _shape(offer: Offer) -> PodShape:
    try:
        return _SHAPE.validate_json(offer.offer_id)
    except ValidationError:
        raise RunpodApiError(f"not a runpod offer: {offer.offer_id!r}") from None
