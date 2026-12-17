"""Reads and writes a run's state in the ArtifactStore (ADR-0004).

The keys are in ``RunLayout``: the plan (written once), the state (changed only by conditional
write through ``RunRepository.update``), the events (numbered, derived from the state changes),
the ledger (entries written once), one heartbeat lease per attempt, and how many events the
watcher has sent to the notifiers.

Each write of the state records the events of its change in the state itself, then writes them
to the event log. Every writer first writes the events of the state it is about to replace, so
an event is never lost, even if the writer that made it crashed.

A repository remembers what it last read or wrote: the plan, which never changes, the state
and its etag, which ``update`` tries first and every read of the state sends as a condition, so
the store sends the state only when it changed, and how many events it knows are written and
sent. Keep one per run for as long as the run is watched, so each pass reads only what changed.
"""

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from io import BytesIO

from pydantic import BaseModel, Field

from distillery.core.api._model import ApiModel
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.documents import find_document, get_document, put_document
from distillery.core.api.events import RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    NotModifiedError,
    ObjectNotFoundError,
    PreconditionFailedError,
)
from distillery.core.run import events
from distillery.core.run.active import ActiveRuns
from distillery.core.run.claim import RunClaim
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
        self._claim = RunClaim(store)
        self._max_update_tries = max_update_tries
        self.ledger = AppendLog(store, self._layout.ledger, LedgerEntry)
        self._plan: Plan | None = None
        self._latest: tuple[RunState, ETag] | None = None
        self._events_written = 0
        """Events ``0`` to ``_events_written - 1`` are known to be in the event log."""
        self._notified: int | None = None

    @property
    def store(self) -> ArtifactStore:
        """The store the run is kept in."""
        return self._store

    def create(self, plan: Plan) -> RunState:
        """Write ``plan`` and its initial state, take the run claim and mark the run active.

        Safe to repeat with the same plan after a crash part-way through: an untouched initial
        state is this same create, repeated after a crash before the run was marked active.
        Raises ``RunExistsError`` for a different plan or a run whose state has moved on, and
        ``AnotherRunActiveError`` if another run holds the claim; the run is then written but
        not active, and a later ``create`` with the same plan starts it.
        """
        if plan.run_id != self.run_id:
            raise ValueError(f"plan is for run {plan.run_id!r}, not {self.run_id!r}")
        try:
            put_document(self._store, self._layout.plan, plan, if_none_match=True)
        except PreconditionFailedError:
            if self.plan() != plan:
                raise RunExistsError(self.run_id) from None
        initial = RunState.for_plan(plan)
        state = _with_events(initial, events.run_started(initial, now=plan.created_at))
        try:
            self._latest = (
                state,
                put_document(self._store, self._layout.state, state, if_none_match=True),
            )
        except PreconditionFailedError:
            if self.state() != state:
                raise RunExistsError(self.run_id) from None
        self._write_events(state)
        self._activate(state.generation)
        return state

    def resume(self) -> RunState:
        """Resume the run (``RunState.resume``) and hand it back to the watcher.

        The claim is taken for the resumed generation before the state changes, so a resume
        that another run's claim refuses changes nothing. Safe to repeat after a crash part-way
        through: the repeat finds the run resumed and only marks it active.
        """
        self._claim.take(self.run_id, self.state().resume().generation)
        state = self.update(RunState.resume)
        self._activate(state.generation)
        return state

    def _activate(self, generation: int) -> None:
        self._claim.take(self.run_id, generation)
        ActiveRuns(self._store).add(self.run_id)

    def plan(self) -> Plan:
        """The run's plan, read once: it never changes after ``create``."""
        if self._plan is None:
            self._plan = self._read(self._layout.plan, Plan)[0]
        return self._plan

    def state(self) -> RunState:
        """The run's state as it is in the store now."""
        return self._read_state()[0]

    def known_state(self) -> RunState:
        """The state as this repository last read or wrote it, read now if it has not yet.

        Saves a read between steps that each update the state they were handed; a step that
        must see other writers' changes calls ``state``.
        """
        return self.state() if self._latest is None else self._latest[0]

    def update(self, change: Callable[[RunState], RunState]) -> RunState:
        """Apply ``change`` to the current state and write the result by conditional write.

        If another writer got in first, re-read and apply ``change`` again. ``change`` must
        therefore check its own conditions against the state it is given each time, and raise
        if the change no longer applies. Returns the state that was written. A change that
        returns the state unchanged writes nothing.

        The state last seen is tried first, since it is usually still current, which saves a
        read. The events of the change are derived from it and written after the state.
        """
        if self._latest is not None:
            written = self._try_update(change, *self._latest, fresh=False)
            if written is not None:
                return written
        for _ in range(self._max_update_tries):
            written = self._try_update(change, *self._read_state(), fresh=True)
            if written is not None:
                return written
        raise StateConflictError(f"{self._layout.state} changed {self._max_update_tries} times")

    def _try_update(
        self, change: Callable[[RunState], RunState], current: RunState, etag: ETag, *, fresh: bool
    ) -> RunState | None:
        """Write ``change(current)`` if ``current`` is still the stored state, else ``None``.

        A state that was not ``fresh`` from the store may be out of date, so a change that does
        not apply to it is tried again on the stored state. A change that leaves it as it is
        writes nothing, as it would on a state read a moment before another writer's change.
        """
        try:
            new = change(current)
        except Exception:
            if fresh:
                raise
            return None
        if new == current:
            return current
        self._write_events(current)
        new = _with_events(new, events.changes(current, new, now=self._clock()), current)
        try:
            written = put_document(self._store, self._layout.state, new, if_match=etag)
        except PreconditionFailedError:
            return None
        self._latest = (new, written)
        self._write_events(new)
        return new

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

    def write_log(self, stage: StageName, attempt_id: AttemptId, number: int, text: bytes) -> None:
        """Write segment ``number`` of what one attempt's node logged."""
        self._store.put(self._layout.log(stage, attempt_id, number), BytesIO(text))

    def read_lease(self, stage: StageName, attempt_id: AttemptId) -> datetime | None:
        """When the attempt's lease was last renewed, by the store's clock, or ``None``.

        Liveness is judged by the store's last-modified time, never by node clocks.
        """
        try:
            return self._store.head(self._layout.lease(stage, attempt_id)).last_modified
        except ObjectNotFoundError:
            return None

    def notified(self) -> int:
        """How many of the run's events were sent to the notifiers. Read once: only this
        repository's ``mark_notified`` changes it."""
        if self._notified is None:
            notified = find_document(self._store, self._layout.notified, Notified)
            self._notified = 0 if notified is None else notified.sent
        return self._notified

    def mark_notified(self, sent: int) -> None:
        """Record that the first ``sent`` events were sent. Only the watcher writes it, so no
        conditional write."""
        put_document(self._store, self._layout.notified, Notified(sent=sent))
        self._notified = sent

    def _event(self, number: int) -> RunEvent:
        return get_document(self._store, self._layout.event(number), RunEvent)[0]

    def _write_events(self, state: RunState) -> None:
        """Write the events of the change that produced ``state``, unless already written by
        this change's writer or the one after it."""
        if state.event_count <= self._events_written:
            return
        first = state.event_count - len(state.latest_events)
        for number, event in enumerate(state.latest_events, start=first):
            with suppress(PreconditionFailedError):
                put_document(self._store, self._layout.event(number), event, if_none_match=True)
        self._events_written = state.event_count

    def _read_state(self) -> tuple[RunState, ETag]:
        known = self._latest
        try:
            latest = self._read(
                self._layout.state, RunState, if_none_match=None if known is None else known[1]
            )
        except NotModifiedError:
            if known is None:
                raise
            latest = known
        self._latest = latest
        return latest

    def _read[M: BaseModel](
        self, key: str, model: type[M], *, if_none_match: ETag | None = None
    ) -> tuple[M, ETag]:
        try:
            return get_document(self._store, key, model, if_none_match=if_none_match)
        except ObjectNotFoundError:
            raise RunNotFoundError(self.run_id) from None


def _with_events(
    state: RunState, new_events: tuple[RunEvent, ...], previous: RunState | None = None
) -> RunState:
    """``state`` recording ``new_events`` as the events of the change that produced it."""
    count = 0 if previous is None else previous.event_count
    return state.model_copy(
        update={"event_count": count + len(new_events), "latest_events": new_events}
    )
