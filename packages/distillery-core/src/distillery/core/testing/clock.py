"""A clock that only moves when a test moves it."""

from datetime import datetime, timedelta

from distillery.core.testing.samples import T0


class ManualClock:
    """Callable clock for tests. Starts at ``T0``, or at ``start``, and advances on request."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or T0

    def __call__(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        """Move the clock forward by ``delta``."""
        if delta < timedelta(0):
            raise ValueError("a clock cannot move backwards")
        self._now += delta
