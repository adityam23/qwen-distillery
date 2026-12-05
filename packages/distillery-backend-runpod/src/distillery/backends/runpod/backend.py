"""The ``runpod`` Backend (ADR-0027).

Runpod has retired spot pods, so every offer is an on-demand GPU pod on Community or Secure
Cloud at its list price; the plan's price cap bounds what a run spends. Pod names carry the run,
stage and attempt (``naming``).
"""

import math
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

from distillery.backends.runpod.lifetime import LIFETIME_COMMAND
from distillery.backends.runpod.naming import parse_pod_name, pod_name
from distillery.backends.runpod.rest import (
    Cloud,
    GpuType,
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
    RunId,
)

NAME: Final = "runpod"
_CAPABILITIES: Final = BackendCapabilities(joins_mesh=True, interruptible=False, privileged=False)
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


class _PodOffer(BaseModel):
    """What ``provision`` needs to create the pod of an offer, kept in ``Offer.offer_id``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cloud: Cloud
    gpu_type: str
    gpu_count: int
    min_vcpus_per_gpu: int
    min_ram_gb_per_gpu: int
    disk_gb: int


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
        """An offer for every GPU type in stock that fits, per cloud, cheapest first; Community
        before Secure at the same price. A stage without GPUs gets none: CPU pods are not
        supported yet."""
        count = requirement.gpu_count
        if count == 0:
            return []
        vcpus = math.ceil(requirement.min_vcpus / count)
        ram_gb = math.ceil(requirement.min_memory_gb / count)
        offers = [
            _offer(
                _PodOffer(
                    cloud=cloud,
                    gpu_type=gpu.id,
                    gpu_count=count,
                    min_vcpus_per_gpu=vcpus,
                    min_ram_gb_per_gpu=ram_gb,
                    disk_gb=requirement.disk_gb,
                ),
                gpu,
            )
            for cloud in _CLOUDS
            for gpu in self._rest.gpu_types(cloud, count, vcpus, ram_gb)
            if gpu.deployable(cloud, count) and _fits(gpu, requirement)
        ]
        # Stable: at the same price, the cloud listed first in _CLOUDS stays first.
        return sorted(offers, key=lambda o: o.price_per_hour)

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        spec = _pod_offer(offer)
        pod = self._rest.create_pod(
            PodSpec(
                name=pod_name(launch.tags),
                image=launch.image,
                command=_with_lifetime(launch),
                env=launch.env | {k: v.get_secret_value() for k, v in launch.secret_env.items()},
                cloud=spec.cloud,
                gpu_type=spec.gpu_type,
                gpu_count=spec.gpu_count,
                min_vcpus_per_gpu=spec.min_vcpus_per_gpu,
                min_ram_gb_per_gpu=spec.min_ram_gb_per_gpu,
                disk_gb=spec.disk_gb,
                registry=self._registry,
            )
        )
        return NodeHandle(backend=NAME, node_id=pod.id, tags=launch.tags)

    def status(self, node: NodeHandle) -> NodeStatus:
        pod = self._rest.get_pod(node.node_id)
        return NodeStatus.TERMINATED if pod is None else _STATUS[pod.status]

    def terminate(self, node: NodeHandle) -> None:
        self._rest.delete_pod(node.node_id)

    def nodes(self, run_id: RunId | None = None) -> list[NodeHandle]:
        handles: list[NodeHandle] = []
        for pod in self._rest.pods():
            tags = parse_pod_name(pod.name)
            if tags is None or pod.status is PodStatus.TERMINATED:
                continue
            if run_id is None or tags.run_id == run_id:
                handles.append(NodeHandle(backend=NAME, node_id=pod.id, tags=tags))
        return handles


def create(settings: RunpodSettings) -> RunpodBackend:
    """The backend with its HTTP client, as built by the ``runpod`` entry point."""
    return RunpodBackend(RestApi.connect(settings), registry=settings.registry)


def _with_lifetime(launch: NodeLaunch) -> tuple[str, ...]:
    """The launch command, under the guard that deletes the pod when its lifetime is up."""
    if launch.max_lifetime is None:
        return launch.command
    seconds = math.ceil(launch.max_lifetime.total_seconds())
    return (LIFETIME_COMMAND, "--seconds", str(seconds), "--", *launch.command)


def _fits(gpu: GpuType, requirement: ResourceRequirement) -> bool:
    return (
        gpu.memory_gb >= requirement.min_gpu_memory_gb
        and (not requirement.gpu_types or gpu.id in requirement.gpu_types)
        and gpu.id not in requirement.excluded_gpu_types
    )


def _offer(spec: _PodOffer, gpu: GpuType) -> Offer:
    return Offer(
        backend=NAME,
        offer_id=spec.model_dump_json(),
        gpu_type=gpu.id,
        gpu_count=spec.gpu_count,
        gpu_memory_gb=gpu.memory_gb,
        price_per_hour=gpu.price.of(spec.cloud) * spec.gpu_count,
        interruptible=False,
    )


def _pod_offer(offer: Offer) -> _PodOffer:
    try:
        return _PodOffer.model_validate_json(offer.offer_id)
    except ValidationError:
        raise RunpodApiError(f"not a runpod offer: {offer.offer_id!r}") from None
