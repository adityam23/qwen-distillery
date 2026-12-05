from datetime import UTC, datetime
from decimal import Decimal

import pytest

from distillery.core.api import RunId
from distillery.core.planner import PlannerSettings, make_plan
from distillery.core.run import Plan
from distillery.core.stages import builtin_programs
from distillery.core.testing import FakeBackend, ManualClock, gpu_offer, noop_graph


@pytest.fixture
def plan() -> Plan:
    """A two-stage noop plan for run ``r1``: ``first`` then ``second``, priced at $0.10 an
    hour with a cap of $1.00 an hour."""
    backend = FakeBackend()
    backend.add_offer(gpu_offer())
    return make_plan(
        noop_graph({"steps": 3}),
        run_id=RunId("r1"),
        image="distillery@sha256:abc",
        backend=backend,
        programs=builtin_programs(),
        settings=PlannerSettings(price_margin=Decimal(9)),
        clock=ManualClock(datetime(2026, 1, 1, tzinfo=UTC)),
    )
