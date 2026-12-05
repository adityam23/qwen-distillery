"""Sends run events to an ntfy topic (ADR-0021).

Each event is one message published as JSON to the server's root URL, so titles and messages
may hold any text. Failures, stalls and budget stops are sent with high priority; progress
events such as ``stage_running`` with low priority.
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field

from distillery.core.api import EventName, EventType, RunEvent, StageStatus, event_name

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


class NtfySettings(BaseModel):
    """A ``notifiers:`` entry of the user config for ``kind: ntfy``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str = Field(min_length=1)
    """The ntfy server, such as ``https://ntfy.sh``."""
    topic: str = Field(min_length=1)
    proxy_url: str | None = None
    """An HTTP proxy for this notifier's requests only (ADR-0030)."""
    timeout_seconds: float = Field(default=10, gt=0)


class NtfyNotifier:
    def __init__(self, settings: NtfySettings, client: httpx.Client | None = None) -> None:
        self._topic = settings.topic
        self._client = client or httpx.Client(
            base_url=settings.url, proxy=settings.proxy_url, timeout=settings.timeout_seconds
        )

    def notify(self, event: RunEvent) -> None:
        response = self._client.post("/", json=message(self._topic, event))
        response.raise_for_status()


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
