"""A notifier that records what it is sent."""

from distillery.core.api.events import RunEvent


class RecordingNotifier:
    """Keeps every event in ``sent``; with ``failing`` set, raises instead."""

    def __init__(self, *, failing: bool = False) -> None:
        self.sent: list[RunEvent] = []
        self.failing = failing

    def notify(self, event: RunEvent) -> None:
        if self.failing:
            raise ConnectionError("notifier unreachable")
        self.sent.append(event)
