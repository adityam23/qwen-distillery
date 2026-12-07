"""In-memory fakes of every interface, for tests (ADR-0005).

The conformance suites that real implementations must pass live in
``distillery.core.testing.contracts`` and need the ``testing`` extra (pytest).
"""

from distillery.core.testing.attempts import lose_attempt, start_attempt
from distillery.core.testing.backend import FakeBackend, NodeLauncher, NullLauncher
from distillery.core.testing.clock import ManualClock
from distillery.core.testing.launcher import InProcessLauncher
from distillery.core.testing.notify import RecordingNotifier
from distillery.core.testing.plugins import (
    check_entry_point,
    check_stage_entry_point,
    node_environment,
)
from distillery.core.testing.samples import (
    FIRST,
    IMAGE,
    ONE_GPU,
    RUN_ID,
    SECOND,
    T0,
    every_event,
    gpu_offer,
    no_node_images,
    node_images,
    node_launch,
    node_tags,
    noop_graph,
    run_event,
    stage_context,
    stage_event,
    stage_messages,
    stage_run_info,
)
from distillery.core.testing.secrets import InMemorySecrets
from distillery.core.testing.site import InProcessSite
from distillery.core.testing.store import InMemoryStore
from distillery.core.testing.tracker import RecordedStage, RecordingTracker

__all__ = [
    "FIRST",
    "IMAGE",
    "ONE_GPU",
    "RUN_ID",
    "SECOND",
    "T0",
    "FakeBackend",
    "InMemorySecrets",
    "InMemoryStore",
    "InProcessLauncher",
    "InProcessSite",
    "ManualClock",
    "NodeLauncher",
    "NullLauncher",
    "RecordedStage",
    "RecordingNotifier",
    "RecordingTracker",
    "check_entry_point",
    "check_stage_entry_point",
    "every_event",
    "gpu_offer",
    "lose_attempt",
    "no_node_images",
    "node_environment",
    "node_images",
    "node_launch",
    "node_tags",
    "noop_graph",
    "run_event",
    "stage_context",
    "stage_event",
    "stage_messages",
    "stage_run_info",
    "start_attempt",
]
