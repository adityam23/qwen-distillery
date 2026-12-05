"""A clock that only moves when a test moves it."""

from datetime import UTC, datetime, timedelta


class ManualClock:
    """Callable clock for tests. Starts at a fixed instant and advances on request."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        """Move the clock forward by ``delta``."""
        if delta < timedelta(0):
            raise ValueError("a clock cannot move backwards")
        self._now += delta
