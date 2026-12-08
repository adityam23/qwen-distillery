"""The part of Runpod's REST API v2 the backend uses: the GPU and CPU catalogs and pod create,
read, list and delete."""

from collections.abc import Iterator, Mapping
from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal, Self

import httpx
from pydantic import Field, JsonValue

from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import BackendError, FrozenModel, LaunchRejectedError, NoCapacityError
from distillery.http import Reply, Service, connect

_MAX_PAGES: Final = 100
_NOT_FOUND: Final = 404
_BAD_REQUEST: Final = 400
_NO_POOL_ACCESS: Final = 403
_NO_CAPACITY_DETAIL: Final = "no longer any instances available"
"""What Runpod's ``detail`` says when a create finds no host for the GPU; a CPU pod's create is
taken to say the same, which no live create has shown yet. Capacity exhaustion has
no machine-readable code of its own: it is a ``400`` like a broken cross-field rule, so only the
wording tells them apart. Any other ``400`` fails on every offer and rejects the launch."""
_REJECTED: Final = frozenset({_BAD_REQUEST, 401, 402, 409, 413, 422})
"""Create answers that no other offer will get past until the user acts: a request that breaks a
rule, a bad key, too little balance, a usage tier limit, a request too large, or a body that fails
validation."""


class RunpodApiError(BackendError):
    """Runpod answered with an error the backend cannot act on."""


class Cloud(StrEnum):
    COMMUNITY = "COMMUNITY"
    SECURE = "SECURE"


class PodStatus(StrEnum):
    PROVISIONING = "PROVISIONING"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    EXITED = "EXITED"
    ERROR = "ERROR"
    TERMINATED = "TERMINATED"


class Availability(StrEnum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"

    @property
    def rank(self) -> int:
        """Higher for more stock."""
        return tuple(Availability).index(self)


class _PerCloud[T](Reply):
    community: T
    secure: T

    def of(self, cloud: Cloud) -> T:
        return self.secure if cloud is Cloud.SECURE else self.community


class GpuType(Reply):
    """A catalog entry, with stock for the cloud and GPU count it was read for."""

    id: str
    memory_gb: int = Field(alias="memory")
    community: bool
    secure: bool
    price: _PerCloud[Decimal]
    """List price of one GPU per hour."""
    max_count: _PerCloud[int] = Field(alias="maxCount")
    availability: Availability = Availability.NONE

    def deployable(self, cloud: Cloud, count: int) -> bool:
        """Offered in ``cloud`` with ``count`` GPUs on one pod, and in stock now."""
        offered = _PerCloud(community=self.community, secure=self.secure)
        return (
            offered.of(cloud)
            and self.max_count.of(cloud) >= count
            and self.availability is not Availability.NONE
        )


class _Catalog(Reply):
    gpus: list[GpuType]


class _VcpuRange(Reply):
    min: int
    max: int


class _CpuPrice(Reply):
    secure_per_vcpu: Decimal = Field(alias="securePerVcpu")


class CpuType(Reply):
    """A CPU flavor of the catalog. CPU pods run on Secure Cloud only, priced per vCPU, with RAM
    and the largest container disk in proportion to their vCPUs."""

    id: str
    vcpu: _VcpuRange
    ram_gb_per_vcpu: int = Field(alias="ramGbPerVcpu")
    max_disk_gb_per_vcpu: int = Field(alias="maxContainerDiskGbPerVcpu")
    price: _CpuPrice
    availability: Availability = Availability.NONE


class _CpuCatalog(Reply):
    cpus: list[CpuType]


class Pod(Reply):
    id: str
    name: str
    status: PodStatus


class _Pagination(Reply):
    next_cursor: str | None = Field(default=None, alias="nextCursor")
    has_next_page: bool = Field(default=False, alias="hasNextPage")


class _PodPage(Reply):
    pods: list[Pod]
    pagination: _Pagination = _Pagination()


class PodHost(FrozenModel):
    """What every host a pod may land on must have. The GPU catalog and pod create take the same
    floors under the same names."""

    cloud: Cloud
    gpu_count: int
    min_vcpus_per_gpu: int
    min_ram_gb_per_gpu: int
    min_cuda_version: str | None = None
    """The lowest CUDA UMD version, as ``major.minor``, the host must have."""

    def gpu_fields(self) -> dict[str, str | int]:
        """The floors as the catalog's query and the create body's ``gpu`` object name them."""
        fields: dict[str, str | int] = {
            "count": self.gpu_count,
            "minVcpuCountPerGpu": self.min_vcpus_per_gpu,
            "minRamPerGpu": self.min_ram_gb_per_gpu,
        }
        if self.min_cuda_version is not None:
            fields["minCudaVersion"] = self.min_cuda_version
        return fields


class GpuPodShape(FrozenModel):
    """The machine of an on-demand GPU pod: where it runs and what it has."""

    kind: Literal["gpu"] = "gpu"
    host: PodHost
    gpu_type: str
    disk_gb: int

    @property
    def label(self) -> str:
        return f"{self.gpu_type} in {self.host.cloud.value}"

    def placement(self) -> dict[str, JsonValue]:
        """The create body's fields that choose the machine."""
        return {
            "cloud": self.host.cloud.value,
            "gpu": {"id": self.gpu_type, **self.host.gpu_fields()},
        }


class CpuPodShape(FrozenModel):
    """The machine of a CPU pod, on Secure Cloud: its flavor and vCPU count."""

    kind: Literal["cpu"]
    cpu_type: str
    vcpus: int
    disk_gb: int

    @property
    def label(self) -> str:
        return f"{self.vcpus} vCPU {self.cpu_type}"

    def placement(self) -> dict[str, JsonValue]:
        """The create body's fields that choose the machine."""
        return {"cloud": Cloud.SECURE.value, "cpu": {"id": self.cpu_type, "vcpuCount": self.vcpus}}


type PodShape = GpuPodShape | CpuPodShape
"""An offer's id. A GPU shape written before CPU pods existed has no ``kind`` and still parses."""


class PodSpec(FrozenModel):
    """An on-demand pod to create."""

    name: str
    image: str
    command: tuple[str, ...]
    """The container command (Docker CMD)."""
    env: Mapping[str, str]
    shape: PodShape
    registry: str | None = None
    """The id of the registry credential to pull ``image`` with, if it is private."""


class RestApi:
    def __init__(self, client: httpx.Client) -> None:
        self._runpod = Service(client, RunpodApiError)

    @classmethod
    def connect(cls, settings: RunpodSettings) -> Self:
        """The API at ``settings.rest_url``, authenticated with ``settings.api_key``."""
        return cls(
            connect(
                settings.rest_url,
                timeout_seconds=settings.timeout_seconds,
                headers={"Authorization": f"Bearer {settings.api_key.get_secret_value()}"},
            )
        )

    def gpu_types(self, host: PodHost) -> list[GpuType]:
        """The GPU catalog with pod stock on hosts that meet ``host``."""
        params: dict[str, str | int] = {
            "include": "AVAILABILITY",
            "product": "POD",
            "cloud": host.cloud.value,
            **host.gpu_fields(),
        }
        response = self._runpod.request("GET", "/catalog/gpus", params=params)
        return self._runpod.parse(response, _Catalog).gpus

    def cpu_types(self) -> list[CpuType]:
        """The CPU catalog with pod stock."""
        params = {"include": "AVAILABILITY", "product": "POD"}
        response = self._runpod.request("GET", "/catalog/cpus", params=params)
        return self._runpod.parse(response, _CpuCatalog).cpus

    def create_pod(self, spec: PodSpec) -> Pod:
        """Create the pod, without a volume disk, since a stopped pod would keep billing for it
        (ADR-0031). Raises ``NoCapacityError`` when Runpod cannot place it and
        ``LaunchRejectedError`` when no pod can be created until the user acts."""
        shape = spec.shape
        body: dict[str, JsonValue] = {
            "name": spec.name,
            "image": spec.image,
            "cmd": list(spec.command),
            "env": dict(spec.env),
            **shape.placement(),
            "disk": shape.disk_gb,
            "startSsh": False,
        }
        if spec.registry is not None:
            body["registry"] = spec.registry
        response = self._runpod.request("POST", "/pods", json=body)
        if self._unplaceable(response):
            detail = self._runpod.detail(response)
            raise NoCapacityError(f"{shape.label}: {detail}")
        if response.status_code in _REJECTED:
            raise LaunchRejectedError(self._runpod.describe(response))
        return self._runpod.parse(response, Pod)

    def _unplaceable(self, response: httpx.Response) -> bool:
        """Whether a create answer means "try the next offer": no host for the machine, or a pool
        this account cannot use (Runpod's create-pod error table)."""
        if response.status_code == _BAD_REQUEST:
            return _NO_CAPACITY_DETAIL in self._runpod.detail(response).lower()
        return response.status_code == _NO_POOL_ACCESS

    def get_pod(self, pod_id: str) -> Pod | None:
        """The pod, or ``None`` once Runpod no longer knows it."""
        response = self._runpod.request("GET", f"/pods/{pod_id}")
        if response.status_code == _NOT_FOUND:
            return None
        return self._runpod.parse(response, Pod)

    def pods(self) -> Iterator[Pod]:
        """Every pod of the account, across all pages."""
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            params = {} if cursor is None else {"cursor": cursor}
            response = self._runpod.request("GET", "/pods", params=params)
            page = self._runpod.parse(response, _PodPage)
            yield from page.pods
            cursor = page.pagination.next_cursor
            if not page.pagination.has_next_page or cursor is None:
                return
        raise RunpodApiError(f"more than {_MAX_PAGES} pages of pods")

    def delete_pod(self, pod_id: str) -> None:
        """Terminate the pod. A pod that is already gone is fine."""
        response = self._runpod.request("DELETE", f"/pods/{pod_id}")
        if response.status_code != _NOT_FOUND:
            self._runpod.check(response)
