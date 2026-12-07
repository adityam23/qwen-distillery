"""The events of a run, derived from the changes to its state (ADR-0021).

Events are a projection of ``state.json``: ``RunRepository`` compares each state it writes with
the one it replaces, and the differences are the events. No caller writes an event, so no state
change can forget one.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import Final

from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome
from distillery.core.run.state import RunState, StageState

_RUN_ENDED: Final = {
    RunOutcome.SUCCEEDED: EventType.RUN_SUCCEEDED,
    RunOutcome.FAILED: EventType.RUN_FAILED,
    RunOutcome.STOPPED: EventType.RUN_STOPPED,
}


def run_started(state: RunState, *, now: datetime) -> tuple[RunEvent, ...]:
    """The events of a new run."""
    return (RunEvent(time=now, type=EventType.RUN_STARTED, run_id=state.run_id),)


def changes(old: RunState, new: RunState, *, now: datetime) -> tuple[RunEvent, ...]:
    """The events of replacing ``old`` with ``new``, in the order they happened.

    Per stage, in plan order: each attempt that ended with an outcome other than the stage's new
    status (for example a lost node put back to ``pending``), then the stage's change of status.
    Last, the end of the run.
    """
    events = [
        event
        for name, stage in new.stages.items()
        for event in _stage_changes(new.run_id, name, old.stage(name), stage, now)
    ]
    if old.outcome is None and new.outcome is not None:
        events.append(RunEvent(time=now, type=_RUN_ENDED[new.outcome], run_id=new.run_id))
    return tuple(events)


def _stage_changes(
    run_id: RunId, name: StageName, old: StageState, new: StageState, now: datetime
) -> Iterator[RunEvent]:
    """One event for each attempt that ended in this change, then one for the stage's new status.

    The current attempt's end is told by the stage's own status event when both agree. That
    event names the attempt while it runs, and when it ended with this very status.
    """
    ended_before = {a.attempt_id for a in old.attempts if a.outcome is not None}
    current = new.current_attempt
    for attempt in new.attempts:
        ended = attempt.ended
        if ended is None or attempt.attempt_id in ended_before:
            continue
        if attempt is current and ended.outcome is new.status:
            continue
        yield _status_changed(run_id, name, attempt.attempt_id, ended.outcome, ended.reason, now)
    if new.status is not old.status:
        speaks = current is not None and current.outcome in (None, new.status)
        attempt_id = current.attempt_id if current is not None and speaks else None
        yield _status_changed(run_id, name, attempt_id, new.status, new.reason, now)


def _status_changed(
    run_id: RunId,
    stage: StageName,
    attempt_id: AttemptId | None,
    status: StageStatus,
    message: str,
    now: datetime,
) -> RunEvent:
    return RunEvent(
        time=now,
        type=EventType.STAGE_STATUS_CHANGED,
        run_id=run_id,
        stage=stage,
        attempt_id=attempt_id,
        status=status,
        message=message,
    )
