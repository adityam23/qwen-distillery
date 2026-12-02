"""Public plugin API of qwen-distillery.

This is the only module of ``distillery.core`` that plugins may import (ADR-0003).
Interfaces and their data models are added here as they are implemented (ADR-0005).
"""

from distillery.core.api.backend import (
    Backend,
    BackendCapabilities,
    BackendError,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    NodeTags,
    Offer,
    ResourceRequirement,
)
from distillery.core.api.ids import AttemptId, RunId, StageKey
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectInfo,
    ObjectNotFoundError,
    PreconditionFailedError,
    StoreError,
)

__all__ = [
    "ArtifactStore",
    "AttemptId",
    "Backend",
    "BackendCapabilities",
    "BackendError",
    "ETag",
    "NoCapacityError",
    "NodeHandle",
    "NodeLaunch",
    "NodeStatus",
    "NodeTags",
    "ObjectInfo",
    "ObjectNotFoundError",
    "Offer",
    "PreconditionFailedError",
    "ResourceRequirement",
    "RunId",
    "StageKey",
    "StoreError",
]
