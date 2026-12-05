"""The watcher's pass over active runs (ADR-0010, ADR-0027, ADR-0028).

``state.json`` is the to-do list. On every pass, for each run with an ``active/`` marker:

- a ``pending`` stage whose needs have all succeeded is started: from the cache if its outputs
  already exist, otherwise on the cheapest offer within the plan's price cap for the stage;
- an active attempt whose heartbeat lease has gone stale is declared lost: the stage goes back
  to ``pending`` and restarts from its last checkpoint, or fails after too many losses that
  were not preemptions;
- an ended attempt whose node was not yet released has its node terminated;
- a run with nothing left to start or watch is settled: an event is written, its marker
  removed and its tracked run ended;
- the run's events not yet sent go to the notifiers (``notify``).

After the runs, nodes that no live attempt owns are terminated.

Every change is one conditional write through ``RunRepository.update``, so a second watcher
or a laptop command racing this one cannot start a stage twice.
"""

import logging
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from distillery.core.api.backend import (
    Backend,
    LaunchRejectedError,
    NoCapacityError,
    NodeLaunch,
    NodeStatus,
    NodeTags,
    Offer,
)
from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.stage import StageKind, StageStatus
from distillery.core.api.store import ArtifactStore
from distillery.core.api.tracker import RunOutcome, Tracker
from distillery.core.clock import Clock, system_clock
from distillery.core.node import NodeEnvironment
from distillery.core.notify import EventRelay, FilteredNotifier
from distillery.core.run.active import ActiveRuns
from distillery.core.run.artifacts import ArtifactCache
from distillery.core.run.orphans import terminate_orphans
from distillery.core.run.plan import Plan, StageSpec
from distillery.core.run.repository import RunRepository
from distillery.core.run.stage_key import stage_key
from distillery.core.run.state import Attempt, RunState, StageState, StaleAttemptError
from distillery.core.stages.program import StageProgram, default_programs
from distillery.core.supervisor import supervisor_command
from distillery.core.tracking import end_run

_log = logging.getLogger(__name__)

_ACTIVE: Final = frozenset(s for s in StageStatus if s.is_active)
_RUN_ENDED: Final = {
    RunOutcome.SUCCEEDED: EventType.RUN_SUCCEEDED,
    RunOutcome.FAILED: EventType.RUN_FAILED,
    RunOutcome.STOPPED: EventType.RUN_STOPPED,
}


@dataclass(frozen=True, slots=True)
class _LaunchFailure:
    reason: str
    rejected: bool
    """No offer can be placed until the user acts, so the stage stalls at once."""


@dataclass(frozen=True, slots=True)
class WatcherSettings:
    poll_interval: timedelta = timedelta(seconds=15)
    max_capacity_wait: timedelta = timedelta(minutes=30)
    """How long a stage waits for capacity before it is marked ``stalled``."""
    lost_after: timedelta = timedelta(minutes=3)
    """How old an attempt's lease may get before its node counts as lost."""
    boot_timeout: timedelta = timedelta(minutes=20)
    """How long a new attempt may go without writing its first lease (provisioning, image
    pull and bootstrap) before its node counts as lost."""
    max_lost_retries: int = 2
    """How often a stage is restarted after losing a node for a reason other than
    preemption, before it fails. Preemptions are always restarted."""
    lifetime_reserve: timedelta = timedelta(hours=1)
    """Added to a stage's estimated duration to give its node's deadline, at which the backend
    ends the node even if no watcher is left."""


class RunWatcher:
    def __init__(
        self,
        store: ArtifactStore,
        backend: Backend,
        settings: WatcherSettings | None = None,
        *,
        node_environment: NodeEnvironment | None = None,
        notifiers: Sequence[FilteredNotifier] = (),
        tracker: Tracker | None = None,
        programs: Mapping[StageKind, StageProgram] | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self._store = store
        self._backend = backend
        self._node_environment = node_environment or NodeEnvironment()
        self._relay = EventRelay(notifiers)
        self._tracker = tracker
        self._settings = settings or WatcherSettings()
        self._programs = programs if programs is not None else default_programs()
        self._clock = clock
        self._active = ActiveRuns(store)
        self._cache = ArtifactCache(store, clock)

    def check_once(self) -> None:
        """One pass over every active run. A failure in one run does not stop the others."""
        for run_id in self._active.list():
            try:
                self.check_run(run_id)
            except Exception:
                _log.exception("checking run %s failed", run_id)
        try:
            for node in terminate_orphans(self._store, self._backend):
                _log.warning("terminated orphan node %s", node.node_id)
        except Exception:
            _log.exception("orphan cleanup failed")

    def check_run(self, run_id: RunId) -> None:
        repo = RunRepository(self._store, run_id, clock=self._clock)
        plan = repo.plan()
        self._recover_lost(repo)
        self._release_nodes(repo)
        for spec in plan.graph.stages:
            if _is_ready(spec, repo.state()):
                self._start(repo, plan, spec)
        self._settle(repo, plan)
        self._relay.relay(repo)

    def _recover_lost(self, repo: RunRepository) -> None:
        for name, stage in repo.state().stages.items():
            attempt = stage.current_attempt
            if stage.status.is_active and attempt is not None and attempt.ended_at is None:
                self._check_alive(repo, name, stage, attempt)

    def _check_alive(
        self, repo: RunRepository, name: StageName, stage: StageState, attempt: Attempt
    ) -> None:
        now = self._clock()
        renewed = repo.read_lease(name, attempt.attempt_id)
        if renewed is not None:
            silent_for, limit = now - renewed, self._settings.lost_after
        else:
            silent_for, limit = now - attempt.started_at, self._settings.boot_timeout
        if silent_for <= limit:
            return
        node_status = None if attempt.node is None else self._backend.status(attempt.node)
        lost = f"node lost: silent for {silent_for}, node {node_status or 'unknown'}"
        _log.warning("%s/%s %s", repo.run_id, name, lost)
        attempt_id = attempt.attempt_id
        preempted = node_status is NodeStatus.PREEMPTED
        losses = sum(a.outcome is StageStatus.FAILED for a in stage.attempts[:-1])
        if not preempted and losses >= self._settings.max_lost_retries:
            if _apply(
                repo,
                lambda s: s.transition(
                    name, attempt_id=attempt_id, expected=_ACTIVE, to=StageStatus.FAILED, now=now
                ),
            ):
                repo.record_status(
                    name, attempt_id, StageStatus.FAILED, message=f"{lost}; too many losses"
                )
            return
        outcome = StageStatus.PREEMPTED if preempted else StageStatus.FAILED
        if _apply(
            repo,
            lambda s: s.requeue_lost(name, attempt_id=attempt_id, outcome=outcome, now=now),
        ):
            repo.record_status(name, attempt_id, outcome, message=lost)
            repo.record_status(
                name, None, StageStatus.PENDING, message="restarting from the last checkpoint"
            )

    def _release_nodes(self, repo: RunRepository) -> None:
        for name, stage in repo.state().stages.items():
            for attempt in stage.attempts:
                if attempt.ended_at is None or attempt.node is None or attempt.node_released:
                    continue
                self._backend.terminate(attempt.node)
                repo.update(
                    lambda s, name=name, a=attempt.attempt_id: s.release_node(name, attempt_id=a)
                )

    def _start(self, repo: RunRepository, plan: Plan, spec: StageSpec) -> None:
        key = self._stage_key(plan, spec, repo.state())
        if self._cache.get(key) is not None:
            if _apply(repo, lambda s: s.complete_from_cache(spec.name, stage_key=key)):
                repo.record_status(spec.name, None, StageStatus.SUCCEEDED)
            return
        cap = plan.placements[spec.name].max_price_per_hour
        offers = [o for o in self._backend.offers(spec.resources) if o.price_per_hour <= cap]
        if not offers:
            self._wait_for_capacity(repo, spec.name, f"no offer at or below {cap}/h")
            return
        attempt_id = AttemptId(secrets.token_hex(6))
        now = self._clock()
        if not _apply(
            repo,
            lambda s: s.start_attempt(spec.name, attempt_id=attempt_id, stage_key=key, now=now),
        ):
            return
        repo.record_status(spec.name, attempt_id, StageStatus.PROVISIONING)
        tags = NodeTags(run_id=repo.run_id, stage=spec.name, attempt_id=attempt_id)
        node_environment = self._node_environment
        launch = NodeLaunch(
            image=plan.image,
            command=supervisor_command(tags),
            env=dict(node_environment.env),
            secret_env=dict(node_environment.secret_env),
            deadline=now
            + plan.placements[spec.name].estimated_duration
            + self._settings.lifetime_reserve,
            tags=tags,
        )
        failure = self._provision(repo, spec.name, attempt_id, offers, launch)
        if failure is None:
            return
        repo.update(lambda s: s.retract_attempt(spec.name, attempt_id=attempt_id, now=now))
        repo.record_status(spec.name, attempt_id, StageStatus.PENDING, message=failure.reason)
        if failure.rejected:
            self._stall(repo, spec.name, failure.reason)
        else:
            self._wait_for_capacity(repo, spec.name, failure.reason)

    def _provision(
        self,
        repo: RunRepository,
        stage: StageName,
        attempt_id: AttemptId,
        offers: Sequence[Offer],
        launch: NodeLaunch,
    ) -> _LaunchFailure | None:
        """Start a node on the first offer that can be placed and record it on the attempt.
        ``None`` once a node runs, otherwise why none could be started."""
        reason = ""
        for offer in offers:
            try:
                node = self._backend.provision(offer, launch)
            except NoCapacityError as error:
                _log.info("offer %s cannot be placed, trying the next: %s", offer.offer_id, error)
                reason = f"no offer could be placed; the last said: {error}"
                continue
            except LaunchRejectedError as error:
                return _LaunchFailure(f"the backend rejected the launch: {error}", rejected=True)
            except Exception as error:
                # A failure that may pass, such as a timeout or a server error. Nothing is
                # counted against the stage: the attempt is retracted and the next pass tries
                # again. A node the backend started anyway is left to the orphan sweep.
                _log.exception("provisioning %s/%s failed", repo.run_id, stage)
                return _LaunchFailure(f"provisioning failed: {error}", rejected=False)
            repo.update(lambda s, node=node: s.with_node(stage, attempt_id=attempt_id, node=node))
            return None
        return _LaunchFailure(reason, rejected=False)

    def _wait_for_capacity(self, repo: RunRepository, stage: StageName, reason: str) -> None:
        now = self._clock()
        state = repo.update(lambda s: s.note_waiting(stage, now=now))
        waiting_since = state.stage(stage).waiting_since
        assert waiting_since is not None
        if now - waiting_since >= self._settings.max_capacity_wait:
            self._stall(repo, stage, f"no node for {now - waiting_since}: {reason}")

    def _stall(self, repo: RunRepository, stage: StageName, reason: str) -> None:
        if _apply(repo, lambda s: s.stall(stage)):
            repo.record_status(stage, None, StageStatus.STALLED, message=reason)

    def _stage_key(self, plan: Plan, spec: StageSpec, state: RunState) -> StageKey:
        program = self._programs[spec.kind]
        input_hashes: list[str] = []
        for need in spec.needs:
            need_key = state.stage(need).stage_key
            manifest = self._cache.get(need_key) if need_key is not None else None
            if manifest is None:
                raise RuntimeError(f"{need!r} succeeded but its output is not committed")
            input_hashes.append(manifest.content_hash)
        return stage_key(
            spec.kind,
            program.params_model.model_validate(spec.params),
            input_hashes,
            program.implementation_version,
            plan.image,
        )

    def _settle(self, repo: RunRepository, plan: Plan) -> None:
        state = repo.state()
        statuses = [state.stage(spec.name).status for spec in plan.graph.stages]
        if any(s.is_active or s is StageStatus.PREEMPTED for s in statuses):
            return
        if any(_is_ready(spec, state) for spec in plan.graph.stages):
            return
        if any(
            a.node is not None and not a.node_released
            for stage in state.stages.values()
            for a in stage.attempts
        ):
            return
        if all(s is StageStatus.SUCCEEDED for s in statuses):
            outcome = RunOutcome.SUCCEEDED
        elif any(s is StageStatus.FAILED for s in statuses):
            outcome = RunOutcome.FAILED
        else:
            outcome = RunOutcome.STOPPED
        if _apply(repo, lambda s: s.settle(outcome)):
            repo.events.append(
                RunEvent(time=self._clock(), type=_RUN_ENDED[outcome], run_id=repo.run_id)
            )
            end_run(self._tracker, repo.run_id, outcome)
        # Last, so a pass that fails before this point settles the run again, and the state
        # makes that repeat announce nothing twice.
        self._active.remove(repo.run_id)


def _apply(repo: RunRepository, change: Callable[[RunState], RunState]) -> bool:
    """Apply a change that only holds if no one else acted first. ``False`` if they did."""
    try:
        repo.update(change)
    except StaleAttemptError:
        return False
    return True


def _is_ready(spec: StageSpec, state: RunState) -> bool:
    """``spec`` is pending, the run is not being stopped, and all its needs succeeded."""
    return (
        not state.stop_requested
        and state.stage(spec.name).status is StageStatus.PENDING
        and all(state.stage(n).status is StageStatus.SUCCEEDED for n in spec.needs)
    )
