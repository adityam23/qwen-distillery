"""Turns a stage graph into a priced plan from live offers (ADR-0011, ADR-0031).

For M1 each stage is priced at the cheapest live offer that fits it, for its estimated
duration plus node start-up. The full budget calculator (memory fit, pilots, allocations) is
built on top of this later.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from pydantic import ValidationError

from distillery.core.api.backend import Backend
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.ids import RunId, StageName
from distillery.core.run.ledger import cost_usd, round_usd
from distillery.core.run.plan import Plan, StageGraph, StagePlacement
from distillery.core.stages.program import StagePrograms


@dataclass(frozen=True, slots=True)
class PlannerSettings:
    boot_overhead: timedelta = timedelta(minutes=5)
    """Added to every stage for provisioning, image pull and bootstrap."""
    price_margin: Decimal = Decimal("0.10")
    """How far above the cheapest live price each stage's price cap is set (ADR-0031)."""


class PlanningError(Exception):
    """The graph cannot be planned: invalid settings, or no offer fits a stage."""


def make_plan(
    graph: StageGraph,
    *,
    run_id: RunId,
    image: str,
    backend: Backend,
    programs: StagePrograms,
    settings: PlannerSettings | None = None,
    clock: Clock = system_clock,
) -> Plan:
    settings = settings or PlannerSettings()
    max_session = backend.capabilities.max_session
    placements: dict[StageName, StagePlacement] = {}
    for spec in graph.stages:
        program = programs.get(spec.kind)
        if program is None:
            raise PlanningError(f"stage {spec.name!r}: no program for kind {spec.kind}")
        try:
            params = program.params_model.model_validate(spec.params)
        except ValidationError as error:
            raise PlanningError(f"stage {spec.name!r} has invalid params:\n{error}") from None
        duration = program.estimate_duration(params) + settings.boot_overhead
        if max_session is not None and duration > max_session:
            raise PlanningError(
                f"stage {spec.name!r}: needs about {duration}, longer than a {backend.name} "
                f"node may run ({max_session})"
            )
        offers = backend.offers(spec.resources)
        if not offers:
            raise PlanningError(f"stage {spec.name!r}: no {backend.name} offer fits it now")
        offer = offers[0]
        placements[spec.name] = StagePlacement(
            offer=offer,
            estimated_duration=duration,
            estimated_cost_usd=cost_usd(offer.price_per_hour, duration),
            max_price_per_hour=round_usd(offer.price_per_hour * (1 + settings.price_margin)),
        )
    return Plan(run_id=run_id, created_at=clock(), image=image, graph=graph, placements=placements)
