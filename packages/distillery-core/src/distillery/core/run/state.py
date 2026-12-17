"""The mutable state of a run, kept in ``runs/<run_id>/state.json`` (ADR-0004, ADR-0010)."""

from collections.abc import Collection
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import NodeHandle
from distillery.core.api.events import RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.stage import ACTIVE_STATUSES, StageStatus
from distillery.core.api.tracker import RunOutcome
from distillery.core.run.plan import Plan


class UnknownStageError(KeyError):
    """The run has no stage of that name."""


class NothingToResumeError(Exception):
    """The run has no stage that ``resume`` can continue."""


class StaleAttemptError(Exception):
    """The attempt is no longer the stage's current attempt, or the stage is not in the
    status the change expected. Another actor changed the stage first."""


class OlderCheckpointError(ValueError):
    """The checkpoint is no newer than the stage's latest, which it must never replace."""


class AttemptNode(ApiModel):
    """The node an attempt runs on and the hourly price of the offer it was placed on."""

    handle: NodeHandle
    price_per_hour: Decimal


class AttemptEnd(ApiModel):
    at: datetime
    outcome: StageStatus
    reason: str = ""
    """Why the attempt ended, if more needs saying than its outcome."""


class Attempt(ApiModel):
    """One execution of a stage on one node."""

    attempt_id: AttemptId
    started_at: datetime
    node: AttemptNode | None = None
    """Set once the node is provisioned."""
    ended: AttemptEnd | None = None
    node_released: bool = False
    """The node was terminated after the attempt ended."""

    @property
    def held_node(self) -> AttemptNode | None:
        """The attempt's node until the watcher releases it."""
        return None if self.node_released else self.node

    @property
    def outcome(self) -> StageStatus | None:
        """How the attempt ended, or ``None`` while it runs."""
        return None if self.ended is None else self.ended.outcome

    def end(self, outcome: StageStatus, *, now: datetime, reason: str = "") -> "Attempt":
        return self.model_copy(update={"ended": AttemptEnd(at=now, outcome=outcome, reason=reason)})


class StageCheckpoint(ApiModel):
    """A checkpoint of a stage, uploaded by one of its attempts (ADR-0012)."""

    attempt_id: AttemptId
    step: int = Field(ge=0)


class StageState(ApiModel):
    status: StageStatus = StageStatus.PENDING
    reason: str = ""
    """Why the stage is in its status, if more needs saying than the status."""
    stage_key: StageKey | None = None
    """The stage's cache key, recorded once its inputs exist."""
    attempts: tuple[Attempt, ...] = ()
    waiting_since: datetime | None = None
    """When the stage first found no capacity while ``pending``; cleared once it starts."""
    checkpoint: StageCheckpoint | None = None
    """The latest checkpoint, which a new attempt continues from."""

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
    generation: int = Field(default=0, ge=0)
    """How many times ``resume`` changed the run. The run claim names the generation it was
    taken for, so a settle of an earlier generation never frees it (ADR-0047)."""
    event_count: int = Field(default=0, ge=0)
    """How many events the run has: they are ``0`` to ``event_count - 1``. Kept by
    ``RunRepository``, which derives the events of each write from the change it makes."""
    latest_events: tuple[RunEvent, ...] = ()
    """The events of the write that produced this state, the last ``len(latest_events)`` of
    the run's events. Kept here so a writer that crashes before writing them to the event log
    loses nothing: the next writer writes them first."""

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
        reason: str = "",
    ) -> "RunState":
        """Move ``stage`` to ``to`` on behalf of ``attempt_id``.

        Raises ``StaleAttemptError`` unless ``attempt_id`` is the stage's current attempt and
        the stage is in one of the ``expected`` statuses. Moving to a status that is not active
        ends the attempt, with ``to`` as its outcome and ``reason`` as why.
        """
        self._current_attempt(stage, attempt_id, expected, f"in {sorted(expected)}")
        if to.is_active:
            return self._with_status(stage, to, reason=reason)
        return self._end_attempt(stage, to, now=now, reason=reason, status=to, status_reason=reason)

    def is_live_attempt(self, stage: StageName, attempt_id: AttemptId) -> bool:
        """Whether ``attempt_id`` is the stage's current attempt and the stage is active."""
        try:
            self._current_attempt(stage, attempt_id, ACTIVE_STATUSES, "an active attempt")
        except StaleAttemptError:
            return False
        return True

    def is_newer_checkpoint(self, stage: StageName, step: int) -> bool:
        """Whether a checkpoint of ``step`` is newer than the stage's latest, if it has one."""
        latest = self.stage(stage).checkpoint
        return latest is None or step > latest.step

    def start_attempt(
        self, stage: StageName, *, attempt_id: AttemptId, stage_key: StageKey, now: datetime
    ) -> "RunState":
        """Move a ``pending`` stage to ``provisioning`` with a new attempt.

        This conditional write is what makes one actor, and only one, start the stage.
        """
        current = self._expect_pending(stage)
        attempt = Attempt(attempt_id=attempt_id, started_at=now)
        return self._with_status(
            stage,
            StageStatus.PROVISIONING,
            stage_key=stage_key,
            attempts=(*current.attempts, attempt),
            waiting_since=None,
        )

    def complete_from_cache(self, stage: StageName, *, stage_key: StageKey) -> "RunState":
        """Mark a ``pending`` stage ``succeeded`` because its outputs are already cached."""
        self._expect_pending(stage)
        return self._with_status(stage, StageStatus.SUCCEEDED, stage_key=stage_key)

    def retract_attempt(
        self, stage: StageName, *, attempt_id: AttemptId, now: datetime, reason: str
    ) -> "RunState":
        """Put a ``provisioning`` stage back to ``pending`` because no node could be had.

        The attempt ends as ``stalled`` for ``reason``; the stage records since when it has
        been waiting.
        """
        current = self._current_attempt(
            stage, attempt_id, {StageStatus.PROVISIONING}, "provisioning", without_node=True
        )
        return self._end_attempt(
            stage,
            StageStatus.STALLED,
            now=now,
            reason=reason,
            status=StageStatus.PENDING,
            waiting_since=current.waiting_since or now,
        )

    def requeue(
        self,
        stage: StageName,
        *,
        attempt_id: AttemptId,
        outcome: StageStatus,
        now: datetime,
        reason: str,
    ) -> "RunState":
        """End the current attempt as ``outcome`` for ``reason`` and put the stage back to
        ``pending``, so it starts again from its last checkpoint: the watcher does this when a
        node is lost, the supervisor when its node is asked to stop."""
        self._current_attempt(stage, attempt_id, ACTIVE_STATUSES, "an active attempt")
        return self._end_attempt(
            stage,
            outcome,
            now=now,
            reason=reason,
            status=StageStatus.PENDING,
            status_reason="restarting from the last checkpoint",
        )

    def resume(self) -> "RunState":
        """Put every resumable stage (stopped, stalled or preempted) back to ``pending`` and
        withdraw the stop request. Every pending stage starts its wait for capacity afresh,
        so time spent stopped never counts towards stalling.

        A run that has not ended and has nothing to resume is returned as it is, so a resume
        that crashed before handing the run back to the watcher can be repeated. Raises
        ``NothingToResumeError`` if the run has ended and no stage is resumable.
        """
        if not self.stop_requested and not any(s.status.is_resumable for s in self.stages.values()):
            if self.outcome is None:
                return self
            raise NothingToResumeError(self.run_id)
        state = self.model_copy(
            update={"stop_requested": False, "outcome": None, "generation": self.generation + 1}
        )
        for name, stage in self.stages.items():
            if stage.status.is_resumable or stage.status is StageStatus.PENDING:
                state = state._with_status(name, StageStatus.PENDING, waiting_since=None)
        return state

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

    def stall(self, stage: StageName, *, reason: str) -> "RunState":
        """Mark a ``pending`` stage ``stalled``: no node could be had, for ``reason``."""
        self._expect_pending(stage)
        return self._with_status(stage, StageStatus.STALLED, reason=reason)

    def record_checkpoint(
        self, stage: StageName, *, attempt_id: AttemptId, step: int
    ) -> "RunState":
        """Make the checkpoint that ``attempt_id`` uploaded for ``step`` the stage's latest.

        Only the stage's live attempt may, so a node that outlived its attempt can never move
        the stage back to an older checkpoint. Raises ``OlderCheckpointError`` if ``step`` is
        no newer than the latest, whichever attempt made it, so an attempt that started over
        instead of resuming cannot replace the checkpoint it should have continued from.
        """
        current = self._current_attempt(stage, attempt_id, ACTIVE_STATUSES, "an active attempt")
        if not self.is_newer_checkpoint(stage, step):
            raise OlderCheckpointError(
                f"{stage} step {step} is not newer than its latest checkpoint"
            )
        checkpoint = StageCheckpoint(attempt_id=attempt_id, step=step)
        return self.with_stage(stage, current.model_copy(update={"checkpoint": checkpoint}))

    def with_node(
        self, stage: StageName, *, attempt_id: AttemptId, node: AttemptNode
    ) -> "RunState":
        """Record the node of the stage's current attempt."""
        return self._replace_attempt(stage, attempt_id, current_only=True, node=node)

    def release_node(self, stage: StageName, *, attempt_id: AttemptId) -> "RunState":
        """Record that the node of an ended attempt was terminated."""
        return self._replace_attempt(stage, attempt_id, current_only=False, node_released=True)

    def _with_status(
        self, stage: StageName, status: StageStatus, *, reason: str = "", **update: object
    ) -> "RunState":
        """Every change of a stage's status goes through here, so a reason never outlives the
        status it explains."""
        current = self.stage(stage)
        return self.with_stage(
            stage, current.model_copy(update={"status": status, "reason": reason, **update})
        )

    def _current_attempt(
        self,
        stage: StageName,
        attempt_id: AttemptId,
        expected: Collection[StageStatus],
        what: str,
        *,
        without_node: bool = False,
    ) -> StageState:
        """The stage, if ``attempt_id`` is its current attempt and its status is ``expected``;
        else ``StaleAttemptError`` saying the attempt is not ``what``."""
        current = self.stage(stage)
        attempt = current.current_attempt
        if (
            attempt is None
            or attempt.attempt_id != attempt_id
            or current.status not in expected
            or (without_node and attempt.node is not None)
        ):
            node = " without a node" if without_node else ""
            raise StaleAttemptError(f"{stage}/{attempt_id} is not {what}{node}")
        return current

    def _end_attempt(
        self,
        stage: StageName,
        outcome: StageStatus,
        *,
        now: datetime,
        reason: str,
        status: StageStatus,
        status_reason: str = "",
        **update: object,
    ) -> "RunState":
        """End the stage's current attempt as ``outcome`` for ``reason`` and move the stage to
        ``status``."""
        current = self.stage(stage)
        ended = current.attempts[-1].end(outcome, now=now, reason=reason)
        return self._with_status(
            stage,
            status,
            reason=status_reason,
            attempts=(*current.attempts[:-1], ended),
            **update,
        )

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
