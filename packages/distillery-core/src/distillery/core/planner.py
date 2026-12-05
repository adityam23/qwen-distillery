"""Turns a stage graph into a priced plan from live offers (ADR-0011, ADR-0027).

For M1 each stage is priced at the cheapest live offer that fits it, for its estimated
duration plus node start-up. The full budget calculator (memory fit, pilots, allocations) is
built on top of this later.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from pydantic import ValidationError

from distillery.core.api.backend import Backend
from distillery.core.api.ids import RunId, StageName
from distillery.core.api.stage import StageKind
from distillery.core.clock import Clock, system_clock
from distillery.core.run.plan import Plan, StageGraph, StagePlacement
from distillery.core.stages.program import StageProgram, default_programs

_HOUR = Decimal(3600)
_CENT = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class PlannerSettings:
    boot_overhead: timedelta = timedelta(minutes=5)
    """Added to every stage for provisioning, image pull and bootstrap."""
    price_margin: Decimal = Decimal("0.10")
    """How far above the planned price the watcher may go without asking (ADR-0027)."""


class PlanningError(Exception):
    """The graph cannot be planned: invalid settings, or no offer fits a stage."""


def make_plan(
    graph: StageGraph,
    *,
    run_id: RunId,
    image: str,
    backend: Backend,
    programs: Mapping[StageKind, StageProgram] | None = None,
    settings: PlannerSettings | None = None,
    clock: Clock = system_clock,
) -> Plan:
    programs = programs if programs is not None else default_programs()
    settings = settings or PlannerSettings()
    placements: dict[StageName, StagePlacement] = {}
    for spec in graph.stages:
        program = programs.get(spec.kind)
        if program is None:
            raise PlanningError(f"stage {spec.name!r}: no program for kind {spec.kind}")
        try:
            params = program.params_model.model_validate(spec.params)
        except ValidationError as error:
            raise PlanningError(f"stage {spec.name!r} has invalid params:\n{error}") from None
        offers = backend.offers(spec.resources)
        if not offers:
            raise PlanningError(f"stage {spec.name!r}: no {backend.name} offer fits it now")
        offer = offers[0]
        duration = program.estimate_duration(params) + settings.boot_overhead
        hours = Decimal(duration.total_seconds()) / _HOUR
        placements[spec.name] = StagePlacement(
            offer=offer,
            estimated_duration=duration,
            estimated_cost_usd=(offer.price_per_hour * hours).quantize(_CENT, ROUND_HALF_UP),
            max_price_per_hour=(offer.price_per_hour * (1 + settings.price_margin)).quantize(
                _CENT, ROUND_HALF_UP
            ),
        )
    return Plan(run_id=run_id, created_at=clock(), image=image, graph=graph, placements=placements)
