"""Stage kinds, stage statuses, the non-semantic settings marker and the file a ``dataset``
stage hands ``train_sft`` (ADR-0004, ADR-0010, ADR-0072)."""

from enum import StrEnum
from typing import Final


class StageKind(StrEnum):
    """What a stage does. ``noop`` checks a setup end to end without doing real work. The
    kinds of ADR-0004 are added with the programs that run them."""

    NOOP = "noop"
    COLLECT = "collect"
    GENERATE = "generate"
    AGREE = "agree"
    FILTER = "filter"
    PUBLISH = "publish"
    SELECT = "select"
    SOLVE = "solve"
    VERIFY = "verify"
    SUMMARISE = "summarise"
    DATASET = "dataset"
    TRAIN_SFT = "train_sft"
    EVAL = "eval"


DATASET_FILE: Final = "train.jsonl.gz"
"""The file of a ``dataset`` stage's outputs that ``train_sft`` trains on: one chat per line,
as a JSON object whose ``messages`` are role and content messages, gzipped (ADR-0072)."""


class StageStatus(StrEnum):
    """Status of a stage in ``state.json``.

    ADR-0004's stage statuses plus ADR-0010's ``bootstrapping`` and ADR-0069's
    ``stopped:quota``. ``relaying``,
    ``stopped:budget`` and ``stopped:degraded`` come with the relay, budget and eval work that
    sets them.
    """

    PENDING = "pending"
    PROVISIONING = "provisioning"
    BOOTSTRAPPING = "bootstrapping"
    RUNNING = "running"
    CHECKPOINTING = "checkpointing"
    FINALIZING = "finalizing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    STOPPED_USER = "stopped:user"
    STOPPED_QUOTA = "stopped:quota"
    """A teacher's quota, such as a free tier's daily cap, was spent (ADR-0069)."""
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
    }
)
_RESUMABLE: Final = frozenset(
    {
        StageStatus.STOPPED_USER,
        StageStatus.STOPPED_QUOTA,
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
