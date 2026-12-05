from datetime import UTC, datetime
from decimal import Decimal

import pytest

from distillery.core.api import Offer, RunId, StageKind, StageName
from distillery.core.planner import PlannerSettings, make_plan
from distillery.core.run import Plan, StageGraph, StageSpec
from distillery.core.stages import builtin_programs
from distillery.core.testing import FakeBackend, ManualClock

CPU_OFFER = Offer(
    backend="fake",
    offer_id="cpu",
    gpu_type=None,
    gpu_count=0,
    gpu_memory_gb=0,
    price_per_hour=Decimal("0.10"),
    interruptible=True,
)


@pytest.fixture
def plan() -> Plan:
    """A two-stage noop plan for run ``r1``: ``first`` then ``second``, priced at $0.10 an
    hour with a cap of $1.00 an hour."""
    backend = FakeBackend()
    backend.add_offer(CPU_OFFER)
    graph = StageGraph(
        stages=(
            StageSpec(name=StageName("first"), kind=StageKind.NOOP, params={"steps": 3}),
            StageSpec(name=StageName("second"), kind=StageKind.NOOP, needs=(StageName("first"),)),
        )
    )
    return make_plan(
        graph,
        run_id=RunId("r1"),
        image="distillery@sha256:abc",
        backend=backend,
        programs=builtin_programs(),
        settings=PlannerSettings(price_margin=Decimal(9)),
        clock=ManualClock(datetime(2026, 1, 1, tzinfo=UTC)),
    )
