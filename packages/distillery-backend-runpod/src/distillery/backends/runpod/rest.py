"""The part of Runpod's REST API v2 the backend uses: the GPU catalog and pod create, read,
list and delete."""

from collections.abc import Iterator, Mapping
from decimal import Decimal
from enum import StrEnum
from typing import Final, Self

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import BackendError, LaunchRejectedError, NoCapacityError

_MAX_PAGES: Final = 100
_NOT_FOUND: Final = 404
_UNPLACEABLE: Final = frozenset({400, 403})
"""Create answers that mean "try the next offer", per Runpod's create-pod error table. Capacity
exhaustion has no code of its own: it is a ``400`` like a broken cross-field rule, and ``403`` is
a GPU pool this account cannot use. A rule violation fails on every offer, so the watcher reports
the last ``detail`` when no offer could be placed."""
_REJECTED: Final = frozenset({401, 402, 409, 413, 422})
"""Create answers that no other offer will get past until the user acts: a bad key, too little
balance, a usage tier limit, a request too large, or a body that fails validation."""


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


class _Reply(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class _PerCloud[T](_Reply):
    community: T
    secure: T

    def of(self, cloud: Cloud) -> T:
        return self.secure if cloud is Cloud.SECURE else self.community


class GpuType(_Reply):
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
        offered = self.secure if cloud is Cloud.SECURE else self.community
        return (
            offered
            and self.max_count.of(cloud) >= count
            and self.availability is not Availability.NONE
        )


class _Catalog(_Reply):
    gpus: list[GpuType]


class Pod(_Reply):
    id: str
    name: str
    status: PodStatus


class _Pagination(_Reply):
    next_cursor: str | None = Field(default=None, alias="nextCursor")
    has_next_page: bool = Field(default=False, alias="hasNextPage")


class _PodPage(_Reply):
    pods: list[Pod]
    pagination: _Pagination = _Pagination()


class _Problem(_Reply):
    detail: str = ""


class PodSpec(BaseModel):
    """An on-demand GPU pod to create."""

    model_config = ConfigDict(frozen=True)

    name: str
    image: str
    command: tuple[str, ...]
    """The container command (Docker CMD)."""
    env: Mapping[str, str]
    cloud: Cloud
    gpu_type: str
    gpu_count: int
    min_vcpus_per_gpu: int
    min_ram_gb_per_gpu: int
    disk_gb: int
    registry: str | None = None
    """The id of the registry credential to pull ``image`` with, if it is private."""


class RestApi:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    @classmethod
    def connect(cls, settings: RunpodSettings) -> Self:
        """The API at ``settings.rest_url``, authenticated with ``settings.api_key``."""
        return cls(
            httpx.Client(
                base_url=settings.rest_url,
                headers={"Authorization": f"Bearer {settings.api_key.get_secret_value()}"},
                timeout=httpx.Timeout(settings.timeout_seconds),
            )
        )

    def gpu_types(
        self, cloud: Cloud, count: int, min_vcpus_per_gpu: int, min_ram_gb_per_gpu: int
    ) -> list[GpuType]:
        """The GPU catalog with pod stock in ``cloud`` for ``count`` GPUs on hosts with at least
        the given vCPUs and RAM per GPU."""
        params: dict[str, str | int] = {
            "include": "AVAILABILITY",
            "product": "POD",
            "cloud": cloud.value,
            "count": count,
            "minVcpuCountPerGpu": min_vcpus_per_gpu,
            "minRamPerGpu": min_ram_gb_per_gpu,
        }
        return _parse(self._client.get("/catalog/gpus", params=params), _Catalog).gpus

    def create_pod(self, spec: PodSpec) -> Pod:
        """Create the pod. Raises ``NoCapacityError`` when Runpod cannot place it and
        ``LaunchRejectedError`` when no pod can be created until the user acts."""
        body: dict[str, JsonValue] = {
            "name": spec.name,
            "image": spec.image,
            "cmd": list(spec.command),
            "env": dict(spec.env),
            "cloud": spec.cloud.value,
            "gpu": {
                "id": spec.gpu_type,
                "count": spec.gpu_count,
                "minVcpuCountPerGpu": spec.min_vcpus_per_gpu,
                "minRamPerGpu": spec.min_ram_gb_per_gpu,
            },
            # No volume disk: a stopped pod would keep billing for it (ADR-0027).
            "disk": spec.disk_gb,
            "startSsh": False,
        }
        if spec.registry is not None:
            body["registry"] = spec.registry
        response = self._client.post("/pods", json=body)
        if response.status_code in _UNPLACEABLE:
            raise NoCapacityError(f"{spec.gpu_type} in {spec.cloud.value}: {_detail(response)}")
        if response.status_code in _REJECTED:
            raise LaunchRejectedError(
                f"{_request(response)}: {response.status_code} {_detail(response)}"
            )
        return _parse(response, Pod)

    def get_pod(self, pod_id: str) -> Pod | None:
        """The pod, or ``None`` once Runpod no longer knows it."""
        response = self._client.get(f"/pods/{pod_id}")
        if response.status_code == _NOT_FOUND:
            return None
        return _parse(response, Pod)

    def pods(self) -> Iterator[Pod]:
        """Every pod of the account, across all pages."""
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            params = {} if cursor is None else {"cursor": cursor}
            page = _parse(self._client.get("/pods", params=params), _PodPage)
            yield from page.pods
            cursor = page.pagination.next_cursor
            if not page.pagination.has_next_page or cursor is None:
                return
        raise RunpodApiError(f"more than {_MAX_PAGES} pages of pods")

    def delete_pod(self, pod_id: str) -> None:
        """Terminate the pod. A pod that is already gone is fine."""
        response = self._client.delete(f"/pods/{pod_id}")
        if response.status_code != _NOT_FOUND:
            _check(response)


def _parse[R: _Reply](response: httpx.Response, reply: type[R]) -> R:
    _check(response)
    try:
        return reply.model_validate_json(response.content)
    except ValidationError as error:
        raise RunpodApiError(f"{_request(response)}: unexpected reply: {error}") from None


def _check(response: httpx.Response) -> None:
    if response.is_error:
        raise RunpodApiError(f"{_request(response)}: {response.status_code} {_detail(response)}")


def _detail(response: httpx.Response) -> str:
    """The problem ``detail`` of an error reply, or the start of its body."""
    try:
        detail = _Problem.model_validate_json(response.content).detail
    except ValidationError:
        detail = ""
    return detail or response.text[:300]


def _request(response: httpx.Response) -> str:
    return f"{response.request.method} {response.request.url.path}"
