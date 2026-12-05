"""Stage kinds, stage statuses and the non-semantic settings marker (ADR-0004, ADR-0010)."""

from enum import StrEnum
from typing import Final


class StageKind(StrEnum):
    """What a stage does. ``noop`` checks a setup end to end without doing real work."""

    GENERATE = "generate"
    FILTER = "filter"
    TRAIN_SFT = "train_sft"
    EVAL = "eval"
    EXPORT = "export"
    NOOP = "noop"


class StageStatus(StrEnum):
    """Status of a stage in ``state.json``.

    ADR-0004's stage statuses plus ADR-0010's ``bootstrapping`` and ``relaying``.
    """

    PENDING = "pending"
    PROVISIONING = "provisioning"
    BOOTSTRAPPING = "bootstrapping"
    RUNNING = "running"
    CHECKPOINTING = "checkpointing"
    FINALIZING = "finalizing"
    RELAYING = "relaying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    STOPPED_BUDGET = "stopped:budget"
    STOPPED_DEGRADED = "stopped:degraded"
    STOPPED_USER = "stopped:user"
    PREEMPTED = "preempted"
    STALLED = "stalled"

    @property
    def is_active(self) -> bool:
        """An attempt holds the stage: it is being provisioned, runs, or hands over."""
        return self in ACTIVE_STATUSES

    @property
    def is_resumable(self) -> bool:
        """The stage stopped early and ``distillery resume`` can continue it."""
        return self in _RESUMABLE


ACTIVE_STATUSES: Final = frozenset(
    {
        StageStatus.PROVISIONING,
        StageStatus.BOOTSTRAPPING,
        StageStatus.RUNNING,
        StageStatus.CHECKPOINTING,
        StageStatus.FINALIZING,
        StageStatus.RELAYING,
    }
)
_RESUMABLE: Final = frozenset(
    {
        StageStatus.STOPPED_BUDGET,
        StageStatus.STOPPED_DEGRADED,
        StageStatus.STOPPED_USER,
        StageStatus.PREEMPTED,
        StageStatus.STALLED,
    }
)


class _NonSemantic:
    def __repr__(self) -> str:
        return "NonSemantic"


NonSemantic: Final = _NonSemantic()
"""Marks a stage setting that does not change the stage's result, so it is left out of the
stage key (ADR-0004). Use as ``verbosity: Annotated[int, NonSemantic] = 1``."""
