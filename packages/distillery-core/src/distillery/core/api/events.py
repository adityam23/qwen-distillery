"""Run lifecycle events (ADR-0021). Written to ``runs/<run_id>/events/`` and sent to notifiers."""

from datetime import datetime
from enum import StrEnum
from typing import Final, Self

from pydantic import model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.stage import StageStatus


class EventType(StrEnum):
    RUN_STARTED = "run_started"
    RUN_SUCCEEDED = "run_succeeded"
    RUN_FAILED = "run_failed"
    RUN_STOPPED = "run_stopped"
    """The run ended early with stages that ``distillery resume`` can continue."""
    STAGE_STATUS_CHANGED = "stage_status_changed"
    STAGE_SHORTENED = "stage_shortened"
    """The overrun policy shortened a stage to fit its budget (ADR-0011)."""


class RunEvent(ApiModel):
    """One lifecycle event of a run."""

    time: datetime
    type: EventType
    run_id: RunId
    stage: StageName | None = None
    attempt_id: AttemptId | None = None
    status: StageStatus | None = None
    """The new status, for ``stage_status_changed``."""
    message: str = ""

    @model_validator(mode="after")
    def _check_fields_for_type(self) -> Self:
        is_stage_event = self.type in {EventType.STAGE_STATUS_CHANGED, EventType.STAGE_SHORTENED}
        if is_stage_event != (self.stage is not None):
            raise ValueError(
                f"{self.type} events must {'' if is_stage_event else 'not '}name a stage"
            )
        if (self.type is EventType.STAGE_STATUS_CHANGED) != (self.status is not None):
            raise ValueError("only stage_status_changed events carry a status")
        return self

    @property
    def name(self) -> str:
        """What notifier filters match: the type, or ``stage_<status>`` for a status change,
        such as ``run_failed`` or ``stage_stalled``."""
        if self.status is not None:
            return f"stage_{self.status}"
        return self.type.value


EVENT_NAMES: Final = frozenset(
    {t.value for t in EventType if t is not EventType.STAGE_STATUS_CHANGED}
    | {f"stage_{s}" for s in StageStatus}
)
"""Every ``RunEvent.name``."""

DEFAULT_NOTIFIED: Final = frozenset(
    {
        "run_succeeded",
        "run_failed",
        "run_stopped",
        "stage_shortened",
        f"stage_{StageStatus.STALLED}",
        f"stage_{StageStatus.STOPPED_BUDGET}",
        f"stage_{StageStatus.STOPPED_DEGRADED}",
    }
)
"""The events a notifier sends unless configured otherwise (ADR-0021)."""
