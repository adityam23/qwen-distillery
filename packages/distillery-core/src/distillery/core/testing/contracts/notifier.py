"""Conformance suite for ``Notifier`` (ADR-0021).

``Notifier`` only sends, so the suite reads back what arrived through a fixture. Subclass
``NotifierContract`` and provide:

- ``notifier``: the notifier under test, delivering where nothing else does;
- ``delivered``: how many notifications have arrived where ``notifier`` delivers;
- ``unreachable``: a notifier set up like ``notifier`` whose destination cannot be reached.
"""

from collections.abc import Callable

import pytest

from distillery.core.api.notify import Notifier
from distillery.core.testing.samples import every_event


class NotifierContract:
    """Behaviour every Notifier must show."""

    def test_every_kind_of_event_is_delivered_once(
        self, notifier: Notifier, delivered: Callable[[], int]
    ) -> None:
        events = every_event()
        for event in events:
            notifier.notify(event)
        assert delivered() == len(events)

    def test_an_event_that_cannot_be_delivered_raises(self, unreachable: Notifier) -> None:
        [event, *_] = every_event()
        with pytest.raises(Exception):  # noqa: B017, PT011 - the protocol names no error type
            unreachable.notify(event)
