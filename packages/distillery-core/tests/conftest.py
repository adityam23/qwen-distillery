from datetime import UTC, datetime

import pytest

from distillery.core.api import RunId, StageKind, StageName
from distillery.core.run import Plan, StageGraph, StageSpec


@pytest.fixture
def plan() -> Plan:
    """A two-stage noop plan for run ``r1``: ``first`` then ``second``."""
    return Plan(
        run_id=RunId("r1"),
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        graph=StageGraph(
            stages=(
                StageSpec(name=StageName("first"), kind=StageKind.NOOP, params={"steps": 3}),
                StageSpec(
                    name=StageName("second"), kind=StageKind.NOOP, needs=(StageName("first"),)
                ),
            )
        ),
    )
