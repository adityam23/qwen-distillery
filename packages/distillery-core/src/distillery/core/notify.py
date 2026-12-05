"""Sends run events to the notifiers (ADR-0021).

The watcher relays: after each pass over a run, every event in the run's log that was not yet
sent goes to each notifier whose filter wants it, in key order. Nodes never notify. Delivery is
at least once and best-effort: a failing notifier is logged and the event is not retried, since
the event log in the store stays the record.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from distillery.core.api.events import RunEvent
from distillery.core.api.notify import Notifier
from distillery.core.run.repository import RunRepository

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FilteredNotifier:
    """A notifier and the event names it is sent; ``None`` sends every event."""

    name: str
    notifier: Notifier
    events: frozenset[str] | None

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
        new = [key for key in repo.events.list_keys() if key not in sent]
        if not new:
            return
        for key in new:
            self._send(repo.events.get(key))
        repo.mark_notified(sent | frozenset(new))

    def _send(self, event: RunEvent) -> None:
        for target in self._notifiers:
            if not target.wants(event):
                continue
            try:
                target.notifier.notify(event)
            except Exception:
                _log.exception("notifier %s could not send %s", target.name, event.name)
