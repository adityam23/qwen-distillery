"""Sends run events to the notifiers (ADR-0021, ADR-0034).

The watcher relays: after each pass over a run, every event of the run that was not yet sent
goes to each notifier whose filter wants it, in the order they happened. A count of the events
sent is the relay's place in the log. It is kept in the store, read once per repository and
cached, so a pass with no new events reads nothing and one with new events reads only those.
Nodes never notify.
Delivery is at least once and best-effort: a failing notifier is logged and the event is not
retried, since the event log in the store stays the record.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from distillery.core.api.events import EventName, RunEvent
from distillery.core.api.notify import Notifier
from distillery.core.run.repository import RunRepository

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FilteredNotifier:
    """A notifier and the event names it is sent; ``None`` sends every event."""

    name: str
    notifier: Notifier
    events: frozenset[EventName] | None

    def wants(self, event: RunEvent) -> bool:
        return self.events is None or event.name in self.events


class EventRelay:
    def __init__(self, notifiers: Sequence[FilteredNotifier]) -> None:
        self._notifiers = tuple(notifiers)

    def relay(self, repo: RunRepository) -> None:
        """Send the run's events that were not sent yet, then record them as sent."""
        if not self._notifiers:
            return
        sent = repo.notified()
        if sent >= repo.known_state().event_count:
            return
        new = repo.events(start=sent)
        for event in new:
            self._send(event)
        repo.mark_notified(sent + len(new))

    def _send(self, event: RunEvent) -> None:
        for target in self._notifiers:
            if not target.wants(event):
                continue
            try:
                target.notifier.notify(event)
            except Exception:
                _log.exception("notifier %s could not send %s", target.name, event.name)
