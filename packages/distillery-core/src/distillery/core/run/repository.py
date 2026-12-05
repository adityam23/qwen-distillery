"""Reads and writes a run's state in the ArtifactStore (ADR-0004).

The keys are in ``RunLayout``: the plan (written once), the state (changed only by conditional
write through ``RunRepository.update``), the events (numbered, derived from the state changes),
the ledger (append-only), one heartbeat lease per attempt, and how many events the watcher has
sent to the notifiers.

Each write of the state records the events of its change in the state itself, then writes them
to the event log. Every writer first writes the events of the state it is about to replace, so
an event is never lost, even if the writer that made it crashed.
"""

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from io import BytesIO

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.events import RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
)
from distillery.core.clock import Clock, system_clock
from distillery.core.run import events
from distillery.core.run.active import ActiveRuns
from distillery.core.run.layout import RunLayout
from distillery.core.run.ledger import LedgerEntry
from distillery.core.run.log import AppendLog
from distillery.core.run.plan import Plan
from distillery.core.run.state import RunState


class Notified(ApiModel):
    """How many of the run's events were sent to the notifiers: events ``0`` to ``sent - 1``."""

    sent: int = Field(ge=0)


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
        self._layout = RunLayout(run_id)
        self._max_update_tries = max_update_tries
        self.ledger = AppendLog(store, self._layout.ledger, LedgerEntry, clock)

    def create(self, plan: Plan) -> RunState:
        """Write ``plan`` and its initial state, and mark the run active.

        Safe to repeat with the same plan after a crash part-way through; raises
        ``RunExistsError`` for a different plan or a run whose state has moved on.
        """
        if plan.run_id != self.run_id:
            raise ValueError(f"plan is for run {plan.run_id!r}, not {self.run_id!r}")
        try:
            self._store.put(self._layout.plan, _dump(plan), if_none_match=True)
        except PreconditionFailedError:
            if self.plan() != plan:
                raise RunExistsError(self.run_id) from None
        initial = RunState.for_plan(plan)
        state = _with_events(initial, events.run_started(initial, now=plan.created_at))
        try:
            self._store.put(self._layout.state, _dump(state), if_none_match=True)
        except PreconditionFailedError:
            # An untouched initial state is this same create, repeated after a crash before the
            # run was marked active. Finishing it is safe.
            if self.state() != state:
                raise RunExistsError(self.run_id) from None
        self._write_events(state)
        ActiveRuns(self._store).add(self.run_id)
        return state

    def plan(self) -> Plan:
        return Plan.model_validate_json(self._read(self._layout.plan)[0])

    def state(self) -> RunState:
        return RunState.model_validate_json(self._read(self._layout.state)[0])

    def update(self, change: Callable[[RunState], RunState]) -> RunState:
        """Apply ``change`` to the current state and write the result by conditional write.

        If another writer got in first, re-read and apply ``change`` again. ``change`` must
        therefore check its own conditions against the state it is given each time, and raise
        if the change no longer applies. Returns the state that was written. A change that
        returns the state unchanged writes nothing.

        The events of the change are derived from it and written after the state.
        """
        for _ in range(self._max_update_tries):
            raw, etag = self._read(self._layout.state)
            current = RunState.model_validate_json(raw)
            new = change(current)
            if new == current:
                return current
            self._write_events(current)
            new = _with_events(new, events.changes(current, new, now=self._clock()), current)
            try:
                self._store.put(self._layout.state, _dump(new), if_match=etag)
            except PreconditionFailedError:
                continue
            self._write_events(new)
            return new
        raise StateConflictError(f"{self._layout.state} changed {self._max_update_tries} times")

    def events(self, start: int = 0) -> list[RunEvent]:
        """The run's events from number ``start`` on, in the order they happened.

        Writes any event of the latest change that its writer did not get to write.
        """
        state = self.state()
        self._write_events(state)
        return [self._event(number) for number in range(start, state.event_count)]

    def write_lease(self, stage: StageName, attempt_id: AttemptId) -> None:
        """Renew the attempt's heartbeat lease (ADR-0010).

        Only the node that runs the attempt writes it, without a conditional write. Each attempt
        has its own lease, so a node that outlives its attempt cannot keep the next one's alive
        or make it look lost.
        """
        self._store.put(self._layout.lease(stage, attempt_id), BytesIO(b""))

    def read_lease(self, stage: StageName, attempt_id: AttemptId) -> datetime | None:
        """When the attempt's lease was last renewed, by the store's clock, or ``None``.

        Liveness is judged by the store's last-modified time, never by node clocks.
        """
        try:
            return self._store.head(self._layout.lease(stage, attempt_id)).last_modified
        except ObjectNotFoundError:
            return None

    def notified(self) -> int:
        """How many of the run's events were sent to the notifiers."""
        try:
            body, _ = self._store.get(self._layout.notified)
        except ObjectNotFoundError:
            return 0
        return Notified.model_validate_json(body.read()).sent

    def mark_notified(self, sent: int) -> None:
        """Record that the first ``sent`` events were sent. Only the watcher writes it, so no
        conditional write."""
        self._store.put(
            self._layout.notified, BytesIO(Notified(sent=sent).model_dump_json().encode())
        )

    def _event(self, number: int) -> RunEvent:
        body, _ = self._store.get(self._layout.event(number))
        return RunEvent.model_validate_json(body.read())

    def _write_events(self, state: RunState) -> None:
        """Write the events of the change that produced ``state``, unless already written."""
        first = state.event_count - len(state.latest_events)
        for number, event in enumerate(state.latest_events, start=first):
            # Written already, if this change's writer or the one after it got there first.
            with suppress(PreconditionFailedError):
                self._store.put(
                    self._layout.event(number),
                    BytesIO(event.model_dump_json().encode()),
                    if_none_match=True,
                )

    def _read(self, key: str) -> tuple[bytes, ETag]:
        try:
            body, etag = self._store.get(key)
        except ObjectNotFoundError:
            raise RunNotFoundError(self.run_id) from None
        return body.read(), etag


def _with_events(
    state: RunState, new_events: tuple[RunEvent, ...], previous: RunState | None = None
) -> RunState:
    """``state`` recording ``new_events`` as the events of the change that produced it."""
    count = 0 if previous is None else previous.event_count
    return state.model_copy(
        update={"event_count": count + len(new_events), "latest_events": new_events}
    )


def _dump(model: Plan | RunState) -> BytesIO:
    return BytesIO(model.model_dump_json(indent=2).encode())
