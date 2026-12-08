"""An in-process stand-in for the parts of Runpod's REST API v2 the backend uses."""

import secrets
from typing import Any, Final

import httpx

from distillery.backends.runpod.backend import RunpodBackend
from distillery.backends.runpod.rest import RestApi
from distillery.http.testing import FakeService, json_body

_URL: Final = "https://rest.runpod.test/v2"
_NO_CAPACITY: Final = "There are no longer any instances available with the requested specs."


class FakeRunpod(FakeService):
    """Pods by id, the GPU catalog with stock per cloud, the CPU catalog, and every pod body and
    catalog query the backend sent.

    GPU and CPU types in ``unplaceable`` stay listed in stock, but creating a pod on one gets
    Runpod's capacity ``400``, as when the last host is taken between the catalog read and the
    create.
    """

    url = _URL

    def __init__(self) -> None:
        super().__init__()
        self.pods: dict[str, dict[str, Any]] = {}
        self.catalog: dict[str, list[dict[str, Any]]] = {
            "COMMUNITY": [
                gpu("NVIDIA RTX A4000", 16, community=0.17, secure=0.25),
                gpu("NVIDIA GeForce RTX 4090", 24, community=0.34, secure=0.69),
                gpu("NVIDIA A100 80GB PCIe", 80, community=1.19, secure=1.39, stock="NONE"),
                gpu("NVIDIA H100 80GB HBM3", 80, community=0, secure=2.69, community_offered=False),
            ],
            "SECURE": [
                gpu("NVIDIA RTX A4000", 16, community=0.17, secure=0.17),
                gpu("NVIDIA H100 80GB HBM3", 80, community=0, secure=2.69, community_offered=False),
                gpu("NVIDIA B200", 180, community=0, secure=5.99, max_count=1),
            ],
        }
        self.cpu_catalog: list[dict[str, Any]] = [
            cpu("cpu3c", ram_gb_per_vcpu=2, max_disk_gb_per_vcpu=10, price=0.03),
            cpu("cpu3g", ram_gb_per_vcpu=4, max_disk_gb_per_vcpu=10, price=0.04),
            cpu("cpu5c", ram_gb_per_vcpu=2, max_disk_gb_per_vcpu=15, price=0.035, stock="NONE"),
        ]
        self.created: list[dict[str, Any]] = []
        self.catalog_queries: list[dict[str, str]] = []
        self.unplaceable: set[str] = set()
        self.page_size = 2

    def rest(self) -> RestApi:
        return RestApi(self.client())

    def backend(self, *, registry: str | None = None) -> RunpodBackend:
        return RunpodBackend(self.rest(), registry=registry)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v2")
        if path == "/catalog/gpus" and request.method == "GET":
            return self._catalog(dict(request.url.params))
        if path == "/catalog/cpus" and request.method == "GET":
            self.catalog_queries.append(dict(request.url.params))
            return httpx.Response(200, json={"cpus": self.cpu_catalog})
        if path == "/pods" and request.method == "GET":
            return self._list(request.url.params.get("cursor"))
        if path == "/pods" and request.method == "POST":
            return self._create(json_body(request))
        pod = self.pods.get(path.removeprefix("/pods/"))
        if pod is None:
            return _problem(404, "pod not found")
        if request.method == "DELETE":
            del self.pods[pod["id"]]
            return httpx.Response(204)
        return httpx.Response(200, json=pod)

    def failed(self, status: int) -> httpx.Response:
        return _problem(status, "upstream trouble")

    def _catalog(self, params: dict[str, str]) -> httpx.Response:
        self.catalog_queries.append(params)
        return httpx.Response(200, json={"gpus": self.catalog[params["cloud"]]})

    def _create(self, body: dict[str, Any]) -> httpx.Response:
        self.created.append(body)
        if (body.get("gpu") or body["cpu"])["id"] in self.unplaceable:
            return _problem(400, _NO_CAPACITY)
        pod_id = secrets.token_hex(6)
        self.pods[pod_id] = {"id": pod_id, "name": body["name"], "status": "PROVISIONING"}
        return httpx.Response(201, json=self.pods[pod_id])

    def _list(self, cursor: str | None) -> httpx.Response:
        pods = list(self.pods.values())
        start = int(cursor or 0)
        end = start + self.page_size
        more = end < len(pods)
        page = {"nextCursor": str(end) if more else None, "hasNextPage": more}
        return httpx.Response(200, json={"pods": pods[start:end], "pagination": page})


def gpu(
    gpu_id: str,
    memory_gb: int,
    *,
    community: float,
    secure: float,
    stock: str = "HIGH",
    community_offered: bool = True,
    max_count: int = 8,
) -> dict[str, Any]:
    """A ``GET /v2/catalog/gpus?include=AVAILABILITY`` entry."""
    return {
        "id": gpu_id,
        "name": gpu_id,
        "memory": memory_gb,
        "community": community_offered,
        "secure": True,
        "price": {"community": community, "secure": secure},
        "maxCount": {"community": max_count, "secure": max_count},
        "availability": stock,
    }


def cpu(
    cpu_id: str,
    *,
    ram_gb_per_vcpu: int,
    max_disk_gb_per_vcpu: int,
    price: float,
    stock: str = "HIGH",
) -> dict[str, Any]:
    """A ``GET /v2/catalog/cpus?include=AVAILABILITY&product=POD`` entry."""
    return {
        "id": cpu_id,
        "name": cpu_id,
        "group": cpu_id[:4].upper(),
        "vcpu": {"min": 2, "max": 32},
        "ramGbPerVcpu": ram_gb_per_vcpu,
        "maxContainerDiskGbPerVcpu": max_disk_gb_per_vcpu,
        "price": {"securePerVcpu": price, "serverlessPerVcpu": price * 1.2},
        "availability": stock,
    }


def _problem(status: int, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"title": "error", "status": status, "detail": detail})
