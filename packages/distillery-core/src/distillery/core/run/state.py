"""The mutable state of a run, kept in ``runs/<run_id>/state.json`` (ADR-0004, ADR-0010)."""

from datetime import datetime
from typing import Literal

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import NodeHandle
from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.run.plan import Plan


class UnknownStageError(KeyError):
    """The run has no stage of that name."""


class Attempt(ApiModel):
    """One execution of a stage on one node."""

    attempt_id: AttemptId
    started_at: datetime
    node: NodeHandle | None = None
    """Set once the node is provisioned."""
    ended_at: datetime | None = None
    outcome: StageStatus | None = None
    """How the attempt ended, set together with ``ended_at``."""


class StageState(ApiModel):
    status: StageStatus = StageStatus.PENDING
    stage_key: StageKey | None = None
    """The stage's cache key, recorded once its inputs exist."""
    attempts: tuple[Attempt, ...] = ()

    @property
    def current_attempt(self) -> Attempt | None:
        """The latest attempt, or ``None`` if the stage never started."""
        return self.attempts[-1] if self.attempts else None


class RunState(ApiModel):
    schema_version: Literal[1] = 1
    run_id: RunId
    stages: dict[StageName, StageState]
    stop_requested: bool = False

    @classmethod
    def for_plan(cls, plan: Plan) -> "RunState":
        """The initial state of ``plan``: every stage pending."""
        return cls(run_id=plan.run_id, stages={s.name: StageState() for s in plan.graph.stages})

    def stage(self, name: StageName) -> StageState:
        try:
            return self.stages[name]
        except KeyError:
            raise UnknownStageError(name) from None

    def with_stage(self, name: StageName, state: StageState) -> "RunState":
        """A copy of this state with ``name`` replaced by ``state``."""
        self.stage(name)
        return self.model_copy(update={"stages": {**self.stages, name: state}})
