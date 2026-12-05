import json
from datetime import UTC, datetime

import httpx
import pytest

from distillery.core.api import EventType, PluginGroup, RunEvent, RunId, StageName, StageStatus
from distillery.core.plugins import load_plugin
from distillery.notifiers.ntfy import PLUGIN, NtfyNotifier, NtfySettings

_TIME = datetime(2026, 12, 5, tzinfo=UTC)
_SETTINGS = NtfySettings(url="https://ntfy.test", topic="runs")


def _stage_event(status: StageStatus, message: str = "") -> RunEvent:
    return RunEvent(
        time=_TIME,
        type=EventType.STAGE_STATUS_CHANGED,
        run_id=RunId("r1"),
        stage=StageName("train"),
        status=status,
        message=message,
    )


def _sent(event: RunEvent, status_code: int = 200) -> dict[str, object]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status_code)

    client = httpx.Client(base_url=_SETTINGS.url, transport=httpx.MockTransport(handle))
    NtfyNotifier(_SETTINGS, client).notify(event)
    [request] = requests
    assert request.method == "POST"
    assert str(request.url) == "https://ntfy.test/"
    return json.loads(request.content)


def test_a_stage_event_is_titled_with_its_run_and_stage() -> None:
    sent = _sent(_stage_event(StageStatus.FAILED, "node lost: silent for 0:05:00"))
    assert sent == {
        "topic": "runs",
        "title": "r1/train: stage_failed",
        "message": "node lost: silent for 0:05:00",
        "tags": ["stage_failed"],
        "priority": 4,
    }


def test_a_run_event_without_a_message_names_itself() -> None:
    sent = _sent(RunEvent(time=_TIME, type=EventType.RUN_SUCCEEDED, run_id=RunId("r1")))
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
def test_priority_follows_how_urgent_the_event_is(status: StageStatus, priority: int) -> None:
    assert _sent(_stage_event(status))["priority"] == priority


def test_a_server_error_is_raised_for_the_relay_to_log() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        _sent(_stage_event(StageStatus.FAILED), status_code=500)


def test_the_ntfy_entry_point_builds_a_notifier() -> None:
    plugin = load_plugin(PluginGroup.NOTIFIERS, "ntfy")
    assert plugin is PLUGIN
    assert isinstance(plugin.build({"url": "https://ntfy.test", "topic": "runs"}), NtfyNotifier)
