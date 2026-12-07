from datetime import UTC, datetime, timedelta

import pytest

from distillery.core.api.clock import system_clock
from distillery.core.testing import ManualClock


def test_manual_clock_advances_only_on_request() -> None:
    clock = ManualClock(datetime(2026, 5, 1, tzinfo=UTC))
    assert clock() == clock()
    clock.advance(timedelta(seconds=30))
    assert clock() == datetime(2026, 5, 1, 0, 0, 30, tzinfo=UTC)


def test_manual_clock_refuses_to_go_back() -> None:
    with pytest.raises(ValueError, match="backwards"):
        ManualClock().advance(timedelta(seconds=-1))


def test_system_clock_is_utc() -> None:
    assert system_clock().tzinfo is UTC
