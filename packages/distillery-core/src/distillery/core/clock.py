"""Time source used by the runtime, injectable so tests can control time."""

from collections.abc import Callable
from datetime import UTC, datetime

Clock = Callable[[], datetime]
"""Returns the current time as a timezone-aware UTC datetime."""


def system_clock() -> datetime:
    """The real clock."""
    return datetime.now(UTC)
