"""The ``runpod`` Backend (ADR-0027).

Runpod has retired spot pods, so every offer is an on-demand GPU pod on Community or Secure
Cloud at its list price; the plan's price cap bounds what a run spends. An offer's id is the
``PodShape`` its pod is created with. Pod names carry the run, stage and attempt (``naming``).
"""

import math
from concurrent.futures import ThreadPoolExecutor
from typing import Final

from pydantic import ValidationError

from distillery.backends.runpod.lifetime import LIFETIME_COMMAND
from distillery.backends.runpod.naming import parse_pod_name, pod_name
from distillery.backends.runpod.rest import (
    Availability,
    Cloud,
    GpuType,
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
        """An offer for every GPU type in stock that fits, per cloud, cheapest first. At the same
        price, more stock first, so fewer creates fail before one is placed; then Community
        before Secure. A stage without GPUs gets none: CPU pods are not supported yet."""
        count = requirement.gpu_count
        if count == 0:
            return []
        vcpus = math.ceil(requirement.min_vcpus / count)
        ram_gb = math.ceil(requirement.min_memory_gb / count)

        def stock(cloud: Cloud) -> list[GpuType]:
            return self._rest.gpu_types(cloud, count, vcpus, ram_gb)

        with ThreadPoolExecutor(max_workers=len(_CLOUDS)) as pool:
            catalogs = list(pool.map(stock, _CLOUDS))
        ranked: list[tuple[Offer, Availability]] = []
        for cloud, catalog in zip(_CLOUDS, catalogs, strict=True):
            for gpu in catalog:
                if not (gpu.deployable(cloud, count) and _fits(gpu, requirement)):
                    continue
                shape = PodShape(
                    cloud=cloud,
                    gpu_type=gpu.id,
                    gpu_count=count,
                    min_vcpus_per_gpu=vcpus,
                    min_ram_gb_per_gpu=ram_gb,
                    disk_gb=requirement.disk_gb,
                )
                ranked.append((_offer(shape, gpu), gpu.availability))
        # Stable: at the same price and stock, the cloud listed first in _CLOUDS stays first.
        ranked.sort(key=lambda r: (r[0].price_per_hour, -r[1].rank))
        return [offer for offer, _ in ranked]

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        pod = self._rest.create_pod(
            PodSpec(
                name=pod_name(launch.tags),
                image=launch.image,
                command=_with_lifetime(launch),
                env=launch.env | {k: v.get_secret_value() for k, v in launch.secret_env.items()},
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


def _offer(shape: PodShape, gpu: GpuType) -> Offer:
    return Offer(
        backend=NAME,
        offer_id=shape.model_dump_json(),
        gpu_type=gpu.id,
        gpu_count=shape.gpu_count,
        gpu_memory_gb=gpu.memory_gb,
        price_per_hour=gpu.price.of(shape.cloud) * shape.gpu_count,
        interruptible=False,
    )


def _shape(offer: Offer) -> PodShape:
    try:
        return PodShape.model_validate_json(offer.offer_id)
    except ValidationError:
        raise RunpodApiError(f"not a runpod offer: {offer.offer_id!r}") from None
