"""Reads and writes a run's state in the ArtifactStore (ADR-0004).

Layout under ``runs/<run_id>/``: ``plan.json`` (written once), ``state.json`` (changed only by
conditional write through ``RunRepository.update``), ``events/`` and ``ledger/`` (append-only).
"""

from collections.abc import Callable
from io import BytesIO

from distillery.core.api.events import RunEvent
from distillery.core.api.ids import RunId
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
)
from distillery.core.clock import Clock, system_clock
from distillery.core.run.ledger import LedgerEntry
from distillery.core.run.log import AppendLog
from distillery.core.run.plan import Plan
from distillery.core.run.state import RunState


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
        """Write ``plan`` and its initial state. Safe to repeat with the same plan after a crash
        part-way through; raises ``RunExistsError`` for a different plan or a run that already
        has state."""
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
            raise RunExistsError(self.run_id) from None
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

    def _read(self, key: str) -> tuple[bytes, ETag]:
        try:
            body, etag = self._store.get(key)
        except ObjectNotFoundError:
            raise RunNotFoundError(self.run_id) from None
        return body.read(), etag


def _dump(model: Plan | RunState) -> BytesIO:
    return BytesIO(model.model_dump_json(indent=2).encode())
