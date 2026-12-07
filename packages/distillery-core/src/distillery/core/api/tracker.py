"""The ``Tracker`` interface (ADR-0005, ADR-0018).

A pipeline run is one tracked run, and each of its stages a tracked run under it. A stage
that restarts on a new node continues the same tracked run, so its metrics form one series.
Supervisors write their stage's run; the watcher ends the pipeline's run once the run settles.

Tracking is best-effort: the store is the record, and callers log a tracker that fails and
carry on.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import JsonValue

from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.stage import StageKind, StageStatus


class RunOutcome(StrEnum):
    """How a settled run ended."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    STOPPED = "stopped"
    """Ended early with stages that ``distillery resume`` can continue."""


@dataclass(frozen=True, slots=True)
class StageRunInfo:
    """What a stage's tracked run is found by and labelled with."""

    run_id: RunId
    stage: StageName
    attempt_id: AttemptId
    kind: StageKind
    stage_key: StageKey
    image: str
    params: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])


class TrackedStage(Protocol):
    """One stage's tracked run, open on the node that runs the stage."""

    def log_metrics(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:
        """Record ``metrics`` at ``step``. A name may hold any characters; a tracker that
        restricts them records the name in a form it accepts."""
        ...

    def end(self, status: StageStatus) -> None:
        """Close the run with the status the attempt ended in."""
        ...


class Tracker(Protocol):
    def start_stage(self, info: StageRunInfo) -> TrackedStage:
        """The stage's tracked run under its pipeline's run, each created if missing. A run
        that exists is reopened and labelled with the new attempt."""
        ...

    def end_run(self, run_id: RunId, outcome: RunOutcome) -> None:
        """Close the pipeline's run and any of its stage runs still open, such as the run of
        a stage whose node was lost for good. Nothing to do if the run was never tracked."""
        ...
