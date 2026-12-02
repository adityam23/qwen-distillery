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
from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import NAME_PATTERN, AttemptId, RunId, StageKey, StageName
from distillery.core.api.plugin import Plugin, PluginGroup
from distillery.core.api.stage import NonSemantic, StageKind, StageStatus
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectInfo,
    ObjectNotFoundError,
    PreconditionFailedError,
    StoreError,
)

__all__ = [
    "NAME_PATTERN",
    "ArtifactStore",
    "AttemptId",
    "Backend",
    "BackendCapabilities",
    "BackendError",
    "ETag",
    "EventType",
    "NoCapacityError",
    "NodeHandle",
    "NodeLaunch",
    "NodeStatus",
    "NodeTags",
    "NonSemantic",
    "ObjectInfo",
    "ObjectNotFoundError",
    "Offer",
    "Plugin",
    "PluginGroup",
    "PreconditionFailedError",
    "ResourceRequirement",
    "RunEvent",
    "RunId",
    "StageKey",
    "StageKind",
    "StageName",
    "StageStatus",
    "StoreError",
]
