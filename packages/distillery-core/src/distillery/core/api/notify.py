"""The ``Notifier`` interface (ADR-0005, ADR-0021)."""

from typing import Protocol

from distillery.core.api.events import RunEvent


class Notifier(Protocol):
    """Tells the user about a run event, for example as a phone push.

    Delivery is best-effort: the event log in the store is the record. The watcher sends each
    event at least once, so a notifier may see one twice.
    """

    def notify(self, event: RunEvent) -> None:
        """Deliver ``event``, raising if that failed."""
        ...
