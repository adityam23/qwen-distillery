"""In-memory Backend with configurable offers and stock, shaped like the Runpod backend."""

import itertools
import threading
from typing import Protocol

from distillery.core.api.backend import (
    BackendCapabilities,
    BackendError,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    Offer,
    ResourceRequirement,
)
from distillery.core.api.ids import RunId


class NodeLauncher(Protocol):
    """Starts and stops whatever plays the role of a node's workload in a test."""

    def start(self, node: NodeHandle, launch: NodeLaunch) -> None: ...

    def stop(self, node: NodeHandle) -> None: ...


class NullLauncher:
    """Launcher that runs nothing."""

    def start(self, node: NodeHandle, launch: NodeLaunch) -> None:
        pass

    def stop(self, node: NodeHandle) -> None:
        pass


class FakeBackend:
    """Thread-safe in-memory Backend that behaves like the Runpod backend.

    Offers and their stock are added with ``add_offer``; like Runpod, they are on-demand GPU
    offers only. Nodes start ``RUNNING`` at once and never reach their ``deadline``;
    ``launches`` keeps what each node was started with, by node id. ``terminate`` called behind
    the watcher's back simulates a lost node, as the live tests do by deleting a pod, and
    ``fail_provision`` a provider that refuses an offer it still lists.
    """

    def __init__(
        self,
        name: str = "fake",
        *,
        capabilities: BackendCapabilities | None = None,
        launcher: NodeLauncher | None = None,
    ) -> None:
        self._name = name
        self._capabilities = capabilities or BackendCapabilities(
            joins_mesh=True, interruptible=False, privileged=False
        )
        self._launcher = launcher or NullLauncher()
        self._offers: dict[str, Offer] = {}
        self._stock: dict[str, int] = {}
        self._nodes: dict[str, tuple[NodeHandle, str]] = {}
        """Live nodes and the offer each took its stock from."""
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._provision_errors: dict[str, Exception] = {}
        self.launches: dict[str, NodeLaunch] = {}

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities

    def add_offer(self, offer: Offer, stock: int = 1) -> None:
        """Make ``offer`` available with ``stock`` nodes."""
        if offer.backend != self._name:
            raise ValueError(f"offer is for backend {offer.backend!r}, not {self._name!r}")
        if offer.gpu_count == 0 or offer.interruptible:
            raise ValueError("like Runpod, the fake backend offers on-demand GPU nodes only")
        with self._lock:
            self._offers[offer.offer_id] = offer
            self._stock[offer.offer_id] = stock

    def fail_provision(self, offer_id: str, error: Exception | None) -> None:
        """Make provisioning ``offer_id`` raise ``error`` while the offer stays listed in stock,
        as when the last host is taken between listing and provisioning. ``None`` undoes it."""
        with self._lock:
            if error is None:
                self._provision_errors.pop(offer_id, None)
            else:
                self._provision_errors[offer_id] = error

    def offers(self, requirement: ResourceRequirement) -> list[Offer]:
        with self._lock:
            matching = [
                o
                for o in self._offers.values()
                if self._stock[o.offer_id] > 0 and _satisfies(o, requirement)
            ]
        return sorted(matching, key=lambda o: (o.price_per_hour, o.offer_id))

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        with self._lock:
            if offer.offer_id not in self._offers:
                raise BackendError(f"unknown offer {offer.offer_id!r}")
            if offer.offer_id in self._provision_errors:
                raise self._provision_errors[offer.offer_id]
            if self._stock[offer.offer_id] <= 0:
                raise NoCapacityError(offer.offer_id)
            self._stock[offer.offer_id] -= 1
            handle = NodeHandle(
                backend=self._name, node_id=f"{self._name}-{next(self._ids)}", tags=launch.tags
            )
            self._nodes[handle.node_id] = (handle, offer.offer_id)
            self.launches[handle.node_id] = launch
        self._launcher.start(handle, launch)
        return handle

    def status(self, node: NodeHandle) -> NodeStatus:
        with self._lock:
            live = node.node_id in self._nodes
        return NodeStatus.RUNNING if live else NodeStatus.TERMINATED

    def terminate(self, node: NodeHandle) -> None:
        """Ends the node; its workload stops without warning."""
        with self._lock:
            entry = self._nodes.pop(node.node_id, None)
            if entry is not None:
                self._stock[entry[1]] += 1
        if entry is not None:
            self._launcher.stop(entry[0])

    def nodes(self, run_id: RunId | None = None) -> list[NodeHandle]:
        with self._lock:
            return [
                handle
                for handle, _ in self._nodes.values()
                if run_id is None or handle.tags.run_id == run_id
            ]


def _satisfies(offer: Offer, req: ResourceRequirement) -> bool:
    if offer.gpu_count != req.gpu_count or offer.gpu_memory_gb < req.min_gpu_memory_gb:
        return False
    if req.gpu_count == 0:
        return True
    if offer.gpu_type is None or offer.gpu_type in req.excluded_gpu_types:
        return False
    return not req.gpu_types or offer.gpu_type in req.gpu_types
