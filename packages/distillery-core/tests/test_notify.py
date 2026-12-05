from datetime import UTC, datetime

import pytest

from distillery.core.api import (
    DEFAULT_NOTIFIED,
    EVENT_NAMES,
    EventType,
    RunEvent,
    RunId,
    RunOutcome,
    StageName,
    StageStatus,
    event_name,
)
from distillery.core.notify import EventRelay, FilteredNotifier
from distillery.core.run import Plan, RunRepository
from distillery.core.testing import InMemoryStore, RecordingNotifier

T0 = datetime(2026, 1, 1, tzinfo=UTC)
FIRST = StageName("first")


def _stage(status: StageStatus) -> RunEvent:
    return RunEvent(
        time=T0,
        type=EventType.STAGE_STATUS_CHANGED,
        run_id=RunId("r1"),
        stage=FIRST,
        status=status,
    )


def _run(event_type: EventType) -> RunEvent:
    return RunEvent(time=T0, type=event_type, run_id=RunId("r1"))


@pytest.fixture
def repo(plan: Plan) -> RunRepository:
    repo = RunRepository(InMemoryStore(), plan.run_id)
    repo.create(plan)
    return repo


def test_event_names_are_the_type_or_the_stage_status() -> None:
    assert _run(EventType.RUN_FAILED).name == "run_failed"
    assert _stage(StageStatus.STALLED).name == "stage_stalled"
    assert _stage(StageStatus.STOPPED_BUDGET).name == "stage_stopped:budget"
    assert DEFAULT_NOTIFIED <= EVENT_NAMES
    with pytest.raises(ValueError, match="named by its status"):
        event_name(EventType.STAGE_STATUS_CHANGED)
    assert "stage_status_changed" not in EVENT_NAMES


def test_each_event_is_sent_once_to_the_notifiers_that_want_it(repo: RunRepository) -> None:
    everything, failures = RecordingNotifier(), RecordingNotifier()
    relay = EventRelay(
        [
            FilteredNotifier("all", everything, None),
            FilteredNotifier("failures", failures, frozenset({event_name(EventType.RUN_FAILED)})),
        ]
    )
    repo.update(lambda s: s.stall(FIRST, reason="no offer"))
    relay.relay(repo)
    repo.update(lambda s: s.settle(RunOutcome.FAILED))
    relay.relay(repo)
    relay.relay(repo)

    assert [e.name for e in everything.sent] == ["run_started", "stage_stalled", "run_failed"]
    assert [e.name for e in failures.sent] == ["run_failed"]
    assert repo.notified() == 3


def test_a_failing_notifier_is_logged_and_does_not_hold_up_the_others(
    repo: RunRepository, caplog: pytest.LogCaptureFixture
) -> None:
    working = RecordingNotifier()
    relay = EventRelay(
        [
            FilteredNotifier("down", RecordingNotifier(failing=True), None),
            FilteredNotifier("up", working, None),
        ]
    )
    relay.relay(repo)
    relay.relay(repo)

    assert [e.name for e in working.sent] == ["run_started"]
    assert "notifier down could not send run_started" in caplog.text


def test_without_notifiers_nothing_is_recorded(repo: RunRepository) -> None:
    EventRelay([]).relay(repo)
    assert repo.notified() == 0
