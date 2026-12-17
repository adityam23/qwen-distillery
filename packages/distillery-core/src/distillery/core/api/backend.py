"""The Backend interface for compute providers (ADR-0005, ADR-0008, ADR-0027).

Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.backend``.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final, Protocol

from pydantic import Field, SecretStr

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import AttemptId, RunId, StageName


class BackendCapabilities(ApiModel):
    """What a backend can do. A stage is only placed where these fit (ADR-0008): the config
    refuses a mesh on a backend whose nodes cannot join it, and the planner a stage that runs
    longer than a node may. Capabilities a later stage needs, such as privileged containers,
    are added with that stage."""

    joins_mesh: bool
    max_session: timedelta | None = None
    """Longest a node may run, or ``None`` for no limit."""


NODE_STOP_GRACE: Final = timedelta(minutes=15)
"""How long before its deadline a node is asked to stop: a backend that ends nodes at their
deadline sends the node command ``SIGTERM`` this long before it and kills it at the deadline.
The supervisor then has the stage checkpoint and exit, and puts the stage back to ``pending``
to continue from that checkpoint (ADR-0066), so its exit grace must be shorter."""

CUDA_VERSION_PATTERN: Final = r"^\d+\.\d+$"
"""A CUDA version as ``major.minor``, such as ``12.8``.

A host's CUDA UMD version is the newest CUDA its installed driver supports: ``nvidia-smi``
reports it as ``CUDA UMD Version``, which older releases labelled ``CUDA Version``."""


class ResourceRequirement(ApiModel):
    """The resources a stage needs from one node."""

    gpu_count: int = Field(ge=0)
    min_gpu_memory_gb: int = Field(default=0, ge=0)
    min_vcpus: int = Field(default=1, ge=1)
    min_memory_gb: int = Field(default=1, ge=1)
    disk_gb: int = Field(default=10, ge=1)
    gpu_types: frozenset[str] = frozenset()
    """If not empty, only these GPU types are acceptable (the user pinned them)."""
    excluded_gpu_types: frozenset[str] = frozenset()
    min_cuda_version: str | None = Field(default=None, pattern=CUDA_VERSION_PATTERN)
    """The lowest CUDA UMD version, as ``major.minor``, the node's host must have. The planner
    sets it from the node image of the stage's kind (ADR-0037)."""


class Offer(ApiModel):
    """A live price for one kind of node, as returned by ``Backend.offers``."""

    backend: str
    offer_id: str
    """Backend-specific identity of the offer, opaque to the core."""
    gpu_type: str | None
    gpu_count: int = Field(ge=0)
    gpu_memory_gb: int = Field(ge=0)
    price_per_hour: Decimal = Field(ge=0)
    """The list price of a node from this offer, in US dollars an hour."""
    interruptible: bool


class NodeTags(ApiModel):
    """Identifies which run, stage and attempt a node belongs to. Backends carry them on the node
    so the orphan sweep can find nodes no live attempt holds (ADR-0027, ADR-0031)."""

    run_id: RunId
    stage: StageName
    attempt_id: AttemptId


class NodeLaunch(ApiModel):
    """What to start on a new node."""

    image: str
    command: tuple[str, ...]
    env: dict[str, str] = Field(default_factory=dict[str, str])
    secret_env: dict[str, SecretStr] = Field(default_factory=dict[str, SecretStr])
    """Environment variables that hold secrets. The node gets them like ``env``; they are
    masked wherever the launch is printed or logged. In M1 the watcher hands nodes their
    secrets this way; the run identity of ADR-0019 replaces it."""
    deadline: datetime | None = None
    """When the node must be gone. The backend ends the node at this time even when no
    watcher is left to terminate it, so a lost watcher cannot leave it billing, and asks it to
    stop ``NODE_STOP_GRACE`` before. It is a fixed time, not a duration, so a node that restarts
    cannot extend it."""
    tags: NodeTags

    def environment(self) -> dict[str, str]:
        """The node's environment: ``env`` and the revealed ``secret_env``. Hand it only to the
        node; never print or log it."""
        return self.env | {
            name: value.get_secret_value() for name, value in self.secret_env.items()
        }


class NodeHandle(ApiModel):
    """A reference to a provisioned node."""

    backend: str
    node_id: str
    tags: NodeTags


class NodeStatus(StrEnum):
    """Provider-side state of a node. Liveness of the stage itself is judged by its
    heartbeat lease, not by this status; the status only labels the cause of a loss
    (ADR-0010, ADR-0032)."""

    PENDING = "pending"
    RUNNING = "running"
    PREEMPTED = "preempted"
    STOPPED = "stopped"
    TERMINATED = "terminated"
    """Terminated by anyone, or no longer known to the provider."""
    FAILED = "failed"


class BackendError(Exception):
    """Base class of Backend errors."""


class NoCapacityError(BackendError):
    """This offer cannot be placed now, for example because its stock ran out. Another offer
    may still be placed."""


class LaunchRejectedError(BackendError):
    """The provider refused the launch itself, not just the offer: no other offer can be
    placed and retrying will not help until the user acts, for example by adding balance or
    fixing an invalid request."""


class Backend(Protocol):
    """A compute provider."""

    @property
    def name(self) -> str: ...

    @property
    def capabilities(self) -> BackendCapabilities: ...

    def offers(self, requirement: ResourceRequirement) -> list[Offer]:
        """Return live offers that satisfy ``requirement``, cheapest first."""
        ...

    def provision(self, offer: Offer, launch: NodeLaunch) -> NodeHandle:
        """Start a node for ``offer``, ended by the backend at ``launch.deadline``.

        Raises ``NoCapacityError`` if this offer cannot be placed now, ``LaunchRejectedError``
        if no offer can be placed until the user acts. Any other error is taken as one that
        may pass, and the launch is tried again later."""
        ...

    def status(self, node: NodeHandle) -> NodeStatus:
        """Return the node's provider-side state."""
        ...

    def terminate(self, node: NodeHandle) -> None:
        """Terminate the node and release everything it bills for. Idempotent."""
        ...

    def nodes(self) -> list[NodeHandle]:
        """Return the tagged nodes that are not terminated. Used for orphan cleanup."""
        ...
