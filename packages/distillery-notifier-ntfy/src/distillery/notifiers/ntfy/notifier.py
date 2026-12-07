"""Sends run events to an ntfy topic (ADR-0021).

Each event is one message published as JSON to the server's root URL, so titles and messages
may hold any text. Failures, stalls and budget stops are sent with high priority; progress
events such as ``stage_running`` with low priority.
"""

from typing import Final

import httpx
from pydantic import Field

from distillery.core.api import (
    EventName,
    EventType,
    FrozenModel,
    RunEvent,
    StageStatus,
    event_name,
)
from distillery.http import Service, connect

_HIGH: Final = 4
_DEFAULT: Final = 3
_LOW: Final = 2

_URGENT: Final = frozenset(
    event_name(of)
    for of in (
        EventType.RUN_FAILED,
        StageStatus.FAILED,
        StageStatus.STALLED,
        StageStatus.STOPPED_BUDGET,
        StageStatus.STOPPED_DEGRADED,
    )
)
_NOTABLE: Final = frozenset(
    event_name(of)
    for of in (
        EventType.RUN_SUCCEEDED,
        EventType.RUN_STOPPED,
        EventType.STAGE_SHORTENED,
        StageStatus.PREEMPTED,
    )
)


class NtfySettings(FrozenModel):
    """A ``notifiers:`` entry of the user config for ``kind: ntfy``."""

    url: str = Field(min_length=1)
    """The ntfy server, such as ``https://ntfy.sh``."""
    topic: str = Field(min_length=1)
    timeout_seconds: float = Field(default=10, gt=0)


class NtfyError(Exception):
    """ntfy did not take a message."""


class NtfyNotifier:
    def __init__(self, settings: NtfySettings, client: httpx.Client | None = None) -> None:
        self._topic = settings.topic
        client = client or connect(settings.url, timeout_seconds=settings.timeout_seconds)
        self._ntfy = Service(client, NtfyError, detail="error")

    def notify(self, event: RunEvent) -> None:
        self._ntfy.call("POST", "/", json=message(self._topic, event))


def message(topic: str, event: RunEvent) -> dict[str, object]:
    """The ntfy JSON message for ``event``."""
    where = event.run_id if event.stage is None else f"{event.run_id}/{event.stage}"
    return {
        "topic": topic,
        "title": f"{where}: {event.name}",
        "message": event.message or event.name,
        "tags": [event.name],
        "priority": _priority(event.name),
    }


def _priority(name: EventName) -> int:
    if name in _URGENT:
        return _HIGH
    if name in _NOTABLE:
        return _DEFAULT
    return _LOW
