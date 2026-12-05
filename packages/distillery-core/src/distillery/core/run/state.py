"""The mutable state of a run, kept in ``runs/<run_id>/state.json`` (ADR-0004, ADR-0010)."""

from collections.abc import Collection
from datetime import datetime
from typing import Literal

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import NodeHandle
from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome
from distillery.core.run.plan import Plan


class UnknownStageError(KeyError):
    """The run has no stage of that name."""


class NothingToResumeError(Exception):
    """The run has no stage that ``resume`` can continue."""


class StaleAttemptError(Exception):
    """The attempt is no longer the stage's current attempt, or the stage is not in the
    status the change expected. Another actor changed the stage first."""


class Attempt(ApiModel):
    """One execution of a stage on one node."""

    attempt_id: AttemptId
    started_at: datetime
    node: NodeHandle | None = None
    """Set once the node is provisioned."""
    ended_at: datetime | None = None
    outcome: StageStatus | None = None
    """How the attempt ended, set together with ``ended_at``."""
    node_released: bool = False
    """The node was terminated after the attempt ended."""


class StageState(ApiModel):
    status: StageStatus = StageStatus.PENDING
    stage_key: StageKey | None = None
    """The stage's cache key, recorded once its inputs exist."""
    attempts: tuple[Attempt, ...] = ()
    waiting_since: datetime | None = None
    """When the stage first found no capacity while ``pending``; cleared once it starts."""

    @property
    def current_attempt(self) -> Attempt | None:
        """The latest attempt, or ``None`` if the stage never started."""
        return self.attempts[-1] if self.attempts else None


class RunState(ApiModel):
    schema_version: Literal[1] = 1
    run_id: RunId
    stages: dict[StageName, StageState]
    stop_requested: bool = False
    outcome: RunOutcome | None = None
    """How the run ended, once the watcher has settled it; cleared by ``resume``."""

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

    def transition(
        self,
        stage: StageName,
        *,
        attempt_id: AttemptId,
        expected: Collection[StageStatus],
        to: StageStatus,
        now: datetime,
    ) -> "RunState":
        """Move ``stage`` to ``to`` on behalf of ``attempt_id``.

        Raises ``StaleAttemptError`` unless ``attempt_id`` is the stage's current attempt and
        the stage is in one of the ``expected`` statuses. Moving to a status that is not active
        ends the attempt, with ``to`` as its outcome.
        """
        current = self.stage(stage)
        attempt = current.current_attempt
        if attempt is None or attempt.attempt_id != attempt_id or current.status not in expected:
            raise StaleAttemptError(f"{stage}/{attempt_id} is not in {sorted(expected)}")
        if not to.is_active:
            attempt = attempt.model_copy(update={"ended_at": now, "outcome": to})
        return self.with_stage(
            stage,
            current.model_copy(
                update={"status": to, "attempts": (*current.attempts[:-1], attempt)}
            ),
        )

    def is_live_attempt(self, stage: StageName, attempt_id: AttemptId) -> bool:
        """Whether ``attempt_id`` is the stage's current attempt and the stage is active."""
        current = self.stage(stage)
        attempt = current.current_attempt
        return attempt is not None and attempt.attempt_id == attempt_id and current.status.is_active

    def start_attempt(
        self, stage: StageName, *, attempt_id: AttemptId, stage_key: StageKey, now: datetime
    ) -> "RunState":
        """Move a ``pending`` stage to ``provisioning`` with a new attempt.

        This conditional write is what makes one actor, and only one, start the stage.
        """
        current = self._expect_pending(stage)
        attempt = Attempt(attempt_id=attempt_id, started_at=now)
        return self.with_stage(
            stage,
            current.model_copy(
                update={
                    "status": StageStatus.PROVISIONING,
                    "stage_key": stage_key,
                    "attempts": (*current.attempts, attempt),
                    "waiting_since": None,
                }
            ),
        )

    def complete_from_cache(self, stage: StageName, *, stage_key: StageKey) -> "RunState":
        """Mark a ``pending`` stage ``succeeded`` because its outputs are already cached."""
        current = self._expect_pending(stage)
        return self.with_stage(
            stage,
            current.model_copy(update={"status": StageStatus.SUCCEEDED, "stage_key": stage_key}),
        )

    def retract_attempt(
        self, stage: StageName, *, attempt_id: AttemptId, now: datetime
    ) -> "RunState":
        """Put a ``provisioning`` stage back to ``pending`` because no node could be had.

        The attempt ends as ``stalled``; the stage records since when it has been waiting.
        """
        current = self.stage(stage)
        attempt = current.current_attempt
        if (
            attempt is None
            or attempt.attempt_id != attempt_id
            or current.status is not StageStatus.PROVISIONING
            or attempt.node is not None
        ):
            raise StaleAttemptError(f"{stage}/{attempt_id} is not provisioning without a node")
        ended = attempt.model_copy(update={"ended_at": now, "outcome": StageStatus.STALLED})
        return self.with_stage(
            stage,
            current.model_copy(
                update={
                    "status": StageStatus.PENDING,
                    "attempts": (*current.attempts[:-1], ended),
                    "waiting_since": current.waiting_since or now,
                }
            ),
        )

    def requeue_lost(
        self, stage: StageName, *, attempt_id: AttemptId, outcome: StageStatus, now: datetime
    ) -> "RunState":
        """End the current attempt, whose node was lost, as ``outcome`` and put the stage back
        to ``pending``, so it starts again from its last checkpoint."""
        if not self.is_live_attempt(stage, attempt_id):
            raise StaleAttemptError(f"{stage}/{attempt_id} is not an active attempt")
        current = self.stage(stage)
        attempt = current.attempts[-1]
        ended = attempt.model_copy(update={"ended_at": now, "outcome": outcome})
        return self.with_stage(
            stage,
            current.model_copy(
                update={"status": StageStatus.PENDING, "attempts": (*current.attempts[:-1], ended)}
            ),
        )

    def resume(self) -> "RunState":
        """Put every resumable stage (stopped, stalled or preempted) back to ``pending`` and
        withdraw the stop request. Every pending stage starts its wait for capacity afresh,
        so time spent stopped never counts towards stalling.

        Raises ``NothingToResumeError`` if no stage is resumable and no stop was requested.
        """
        if not self.stop_requested and not any(s.status.is_resumable for s in self.stages.values()):
            raise NothingToResumeError(self.run_id)
        stages = {
            name: stage.model_copy(update={"status": StageStatus.PENDING, "waiting_since": None})
            if stage.status.is_resumable or stage.status is StageStatus.PENDING
            else stage
            for name, stage in self.stages.items()
        }
        return self.model_copy(update={"stages": stages, "stop_requested": False, "outcome": None})

    def settle(self, outcome: RunOutcome) -> "RunState":
        """Record how the run ended. Raises ``StaleAttemptError`` if it was settled already, so
        only the first watcher to settle it announces the end."""
        if self.outcome is not None:
            raise StaleAttemptError(f"{self.run_id} already ended {self.outcome}")
        return self.model_copy(update={"outcome": outcome})

    def note_waiting(self, stage: StageName, *, now: datetime) -> "RunState":
        """Record that a ``pending`` stage found no capacity, if not recorded already."""
        current = self._expect_pending(stage)
        if current.waiting_since is not None:
            return self
        return self.with_stage(stage, current.model_copy(update={"waiting_since": now}))

    def stall(self, stage: StageName) -> "RunState":
        """Mark a ``pending`` stage ``stalled``: it waited too long for capacity."""
        current = self._expect_pending(stage)
        return self.with_stage(stage, current.model_copy(update={"status": StageStatus.STALLED}))

    def with_node(self, stage: StageName, *, attempt_id: AttemptId, node: NodeHandle) -> "RunState":
        """Record the node of the stage's current attempt."""
        return self._replace_attempt(stage, attempt_id, current_only=True, node=node)

    def release_node(self, stage: StageName, *, attempt_id: AttemptId) -> "RunState":
        """Record that the node of an ended attempt was terminated."""
        return self._replace_attempt(stage, attempt_id, current_only=False, node_released=True)

    def _expect_pending(self, stage: StageName) -> StageState:
        current = self.stage(stage)
        if current.status is not StageStatus.PENDING:
            raise StaleAttemptError(f"{stage} is {current.status}, not pending")
        return current

    def _replace_attempt(
        self, stage: StageName, attempt_id: AttemptId, *, current_only: bool, **update: object
    ) -> "RunState":
        current = self.stage(stage)
        attempts = list(current.attempts)
        for index, attempt in enumerate(attempts):
            if attempt.attempt_id == attempt_id and (
                not current_only or index == len(attempts) - 1
            ):
                attempts[index] = attempt.model_copy(update=update)
                return self.with_stage(
                    stage, current.model_copy(update={"attempts": tuple(attempts)})
                )
        raise StaleAttemptError(
            f"{stage}/{attempt_id} is not {'the current' if current_only else 'an'} attempt"
        )
