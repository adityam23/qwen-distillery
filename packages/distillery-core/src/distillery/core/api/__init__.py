"""Public plugin API of qwen-distillery.

This is the only module of ``distillery.core`` that plugins may import (ADR-0003).
Interfaces and their data models are added here as they are implemented (ADR-0005).
"""

from distillery.core.api._model import FrozenModel
from distillery.core.api.backend import (
    Backend,
    BackendCapabilities,
    BackendError,
    LaunchRejectedError,
    NoCapacityError,
    NodeHandle,
    NodeLaunch,
    NodeStatus,
    NodeTags,
    Offer,
    ResourceRequirement,
)
from distillery.core.api.events import (
    DEFAULT_NOTIFIED,
    EVENT_NAMES,
    EventName,
    EventType,
    RunEvent,
    event_name,
)
from distillery.core.api.ids import NAME_PATTERN, AttemptId, RunId, StageKey, StageName
from distillery.core.api.mesh import MESH_PROXY_ENV, mesh_proxy
from distillery.core.api.notify import Notifier
from distillery.core.api.plugin import Plugin, PluginGroup
from distillery.core.api.program import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    Command,
    CommandName,
    Progress,
    StageChannel,
    StageContext,
    StageMessage,
    StageProgram,
    StagePrograms,
    params_as,
    parse_message,
    python_module_command,
    read_context,
)
from distillery.core.api.secrets import (
    SECRET_NAME_PATTERN,
    SECRET_SCHEME,
    SecretError,
    SecretNotFoundError,
    SecretProvider,
    SecretRef,
)
from distillery.core.api.stage import NonSemantic, StageKind, StageStatus
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    NotModifiedError,
    ObjectInfo,
    ObjectNotFoundError,
    PreconditionFailedError,
    StoreError,
)
from distillery.core.api.tracker import RunOutcome, StageRunInfo, TrackedStage, Tracker

__all__ = [
    "DEFAULT_NOTIFIED",
    "EVENT_NAMES",
    "EXIT_RESUMABLE",
    "MESH_PROXY_ENV",
    "NAME_PATTERN",
    "SECRET_NAME_PATTERN",
    "SECRET_SCHEME",
    "ArtifactStore",
    "AttemptId",
    "Backend",
    "BackendCapabilities",
    "BackendError",
    "CheckpointSaved",
    "Command",
    "CommandName",
    "ETag",
    "EventName",
    "EventType",
    "FrozenModel",
    "LaunchRejectedError",
    "NoCapacityError",
    "NodeHandle",
    "NodeLaunch",
    "NodeStatus",
    "NodeTags",
    "NonSemantic",
    "NotModifiedError",
    "Notifier",
    "ObjectInfo",
    "ObjectNotFoundError",
    "Offer",
    "Plugin",
    "PluginGroup",
    "PreconditionFailedError",
    "Progress",
    "ResourceRequirement",
    "RunEvent",
    "RunId",
    "RunOutcome",
    "SecretError",
    "SecretNotFoundError",
    "SecretProvider",
    "SecretRef",
    "StageChannel",
    "StageContext",
    "StageKey",
    "StageKind",
    "StageMessage",
    "StageName",
    "StageProgram",
    "StagePrograms",
    "StageRunInfo",
    "StageStatus",
    "StoreError",
    "TrackedStage",
    "Tracker",
    "event_name",
    "mesh_proxy",
    "params_as",
    "parse_message",
    "python_module_command",
    "read_context",
]
