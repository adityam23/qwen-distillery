"""Reads and writes a run's state in the ArtifactStore (ADR-0004).

Layout under ``runs/<run_id>/``: ``plan.json`` (written once), ``state.json`` (changed only by
conditional write through ``RunRepository.update``), ``events/`` and ``ledger/`` (append-only),
``leases/<stage>/<attempt>`` (heartbeats), and ``notified.json`` (the events the watcher has sent
to the notifiers).
"""

from collections.abc import Callable
from datetime import datetime
from io import BytesIO

from distillery.core.api._model import ApiModel
from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
)
from distillery.core.clock import Clock, system_clock
from distillery.core.run.active import ActiveRuns
from distillery.core.run.ledger import LedgerEntry
from distillery.core.run.log import AppendLog
from distillery.core.run.plan import Plan
from distillery.core.run.state import RunState


class Notified(ApiModel):
    """The keys of the run's events that were sent to the notifiers."""

    keys: list[str]


class RunNotFoundError(LookupError):
    """The run has no plan or state in the store."""


class RunExistsError(Exception):
    """A different run with this id already exists."""


class StateConflictError(Exception):
    """``state.json`` kept changing underneath an update until the retries ran out."""


class RunRepository:
    """The single way to read and change one run's state."""

    def __init__(
        self,
        store: ArtifactStore,
        run_id: RunId,
        *,
        clock: Clock = system_clock,
        max_update_tries: int = 5,
    ) -> None:
        self._store = store
        self._clock = clock
        self.run_id = run_id
        self._root = f"runs/{run_id}/"
        self._max_update_tries = max_update_tries
        self.events = AppendLog(store, f"{self._root}events/", RunEvent, clock)
        self.ledger = AppendLog(store, f"{self._root}ledger/", LedgerEntry, clock)

    @property
    def _plan_key(self) -> str:
        return f"{self._root}plan.json"

    @property
    def _state_key(self) -> str:
        return f"{self._root}state.json"

    def create(self, plan: Plan) -> RunState:
        """Write ``plan`` and its initial state, and mark the run active.

        Safe to repeat with the same plan after a crash part-way through; raises
        ``RunExistsError`` for a different plan or a run whose state has moved on.
        """
        if plan.run_id != self.run_id:
            raise ValueError(f"plan is for run {plan.run_id!r}, not {self.run_id!r}")
        try:
            self._store.put(self._plan_key, _dump(plan), if_none_match=True)
        except PreconditionFailedError:
            if self.plan() != plan:
                raise RunExistsError(self.run_id) from None
        state = RunState.for_plan(plan)
        try:
            self._store.put(self._state_key, _dump(state), if_none_match=True)
        except PreconditionFailedError:
            # An untouched initial state is this same create, repeated after a crash before the
            # run was marked active. Finishing it is safe.
            if self.state() != state:
                raise RunExistsError(self.run_id) from None
        ActiveRuns(self._store).add(self.run_id)
        return state

    def plan(self) -> Plan:
        return Plan.model_validate_json(self._read(self._plan_key)[0])

    def state(self) -> RunState:
        return RunState.model_validate_json(self._read(self._state_key)[0])

    def update(self, change: Callable[[RunState], RunState]) -> RunState:
        """Apply ``change`` to the current state and write the result by conditional write.

        If another writer got in first, re-read and apply ``change`` again. ``change`` must
        therefore check its own conditions against the state it is given each time, and raise
        if the change no longer applies. Returns the state that was written. A change that
        returns the state unchanged writes nothing.
        """
        for _ in range(self._max_update_tries):
            raw, etag = self._read(self._state_key)
            current = RunState.model_validate_json(raw)
            new = change(current)
            if new == current:
                return current
            try:
                self._store.put(self._state_key, _dump(new), if_match=etag)
            except PreconditionFailedError:
                continue
            return new
        raise StateConflictError(f"{self._state_key} changed {self._max_update_tries} times")

    def record_status(
        self,
        stage: StageName,
        attempt_id: AttemptId | None,
        status: StageStatus,
        message: str = "",
    ) -> None:
        """Append a ``stage_status_changed`` event."""
        self.events.append(
            RunEvent(
                time=self._clock(),
                type=EventType.STAGE_STATUS_CHANGED,
                run_id=self.run_id,
                stage=stage,
                attempt_id=attempt_id,
                status=status,
                message=message,
            )
        )

    def write_lease(self, stage: StageName, attempt_id: AttemptId) -> None:
        """Renew the attempt's heartbeat lease (ADR-0010).

        Only the node that runs the attempt writes it, without a conditional write. Each attempt
        has its own lease, so a node that outlives its attempt cannot keep the next one's alive
        or make it look lost.
        """
        self._store.put(self._lease_key(stage, attempt_id), BytesIO(b""))

    def read_lease(self, stage: StageName, attempt_id: AttemptId) -> datetime | None:
        """When the attempt's lease was last renewed, by the store's clock, or ``None``.

        Liveness is judged by the store's last-modified time, never by node clocks.
        """
        try:
            return self._store.head(self._lease_key(stage, attempt_id)).last_modified
        except ObjectNotFoundError:
            return None

    def notified(self) -> frozenset[str]:
        """The keys of the events already sent to the notifiers."""
        try:
            body, _ = self._store.get(self._notified_key)
        except ObjectNotFoundError:
            return frozenset()
        return frozenset(Notified.model_validate_json(body.read()).keys)

    def mark_notified(self, keys: frozenset[str]) -> None:
        """Replace the sent keys. Only the watcher writes them, so no conditional write."""
        body = Notified(keys=sorted(keys)).model_dump_json().encode()
        self._store.put(self._notified_key, BytesIO(body))

    @property
    def _notified_key(self) -> str:
        return f"{self._root}notified.json"

    def _lease_key(self, stage: StageName, attempt_id: AttemptId) -> str:
        return f"{self._root}leases/{stage}/{attempt_id}"

    def _read(self, key: str) -> tuple[bytes, ETag]:
        try:
            body, etag = self._store.get(key)
        except ObjectNotFoundError:
            raise RunNotFoundError(self.run_id) from None
        return body.read(), etag


def _dump(model: Plan | RunState) -> BytesIO:
    return BytesIO(model.model_dump_json(indent=2).encode())
