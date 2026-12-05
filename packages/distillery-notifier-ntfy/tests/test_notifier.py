from collections.abc import Callable

import pytest

from distillery.core.api import EventType, Notifier, PluginGroup, StageStatus
from distillery.core.testing import check_entry_point, run_event, stage_event
from distillery.core.testing.contracts import NotifierContract
from distillery.notifiers.ntfy import PLUGIN, NtfyError
from distillery.notifiers.ntfy.testing import FakeNtfy, published


@pytest.fixture
def ntfy() -> FakeNtfy:
    return FakeNtfy()


class TestNtfyContract(NotifierContract):
    @pytest.fixture
    def notifier(self, ntfy: FakeNtfy) -> Notifier:
        return ntfy.notifier()

    @pytest.fixture
    def delivered(self, ntfy: FakeNtfy) -> Callable[[], int]:
        return lambda: len(published(ntfy.client(), "runs"))

    @pytest.fixture
    def unreachable(self, ntfy: FakeNtfy) -> Notifier:
        ntfy.unreachable = True
        return ntfy.notifier()


@pytest.mark.parametrize(
    ("failure", "unreachable", "reason"),
    [(503, False, "POST /: 503 busy"), (None, True, "POST /: unreachable")],
)
def test_undelivered_events_raise_ntfy_errors(
    ntfy: FakeNtfy, failure: int | None, unreachable: bool, reason: str
) -> None:
    ntfy.failure, ntfy.unreachable = failure, unreachable
    with pytest.raises(NtfyError, match=reason):
        ntfy.notifier().notify(stage_event(StageStatus.FAILED))


def test_a_stage_event_is_titled_with_its_run_and_stage(ntfy: FakeNtfy) -> None:
    ntfy.notifier().notify(stage_event(StageStatus.FAILED, message="node lost"))
    assert ntfy.topics["runs"] == [
        {
            "topic": "runs",
            "title": "r1/first: stage_failed",
            "message": "node lost",
            "tags": ["stage_failed"],
            "priority": 4,
        }
    ]


def test_a_run_event_without_a_message_names_itself(ntfy: FakeNtfy) -> None:
    ntfy.notifier().notify(run_event(EventType.RUN_SUCCEEDED))
    [sent] = ntfy.topics["runs"]
    assert (sent["title"], sent["message"], sent["priority"]) == (
        "r1: run_succeeded",
        "run_succeeded",
        3,
    )


@pytest.mark.parametrize(
    ("status", "priority"),
    [
        (StageStatus.STOPPED_BUDGET, 4),
        (StageStatus.STALLED, 4),
        (StageStatus.PREEMPTED, 3),
        (StageStatus.RUNNING, 2),
    ],
)
def test_priority_follows_how_urgent_the_event_is(
    ntfy: FakeNtfy, status: StageStatus, priority: int
) -> None:
    ntfy.notifier().notify(stage_event(status))
    assert ntfy.topics["runs"][0]["priority"] == priority


def test_the_ntfy_entry_point_builds_a_notifier() -> None:
    check_entry_point(
        PluginGroup.NOTIFIERS, "ntfy", PLUGIN, {"url": "https://ntfy.test", "topic": "runs"}
    )
