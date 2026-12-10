"""Turns a stage graph into a priced plan from live offers (ADR-0011, ADR-0031, ADR-0037).

Each stage runs the node image of its kind, and only offers whose CUDA UMD version is at
least that image's CUDA version fit it. For M1 each stage is priced at the cheapest live offer
that fits it, for its estimated duration plus node start-up. The full budget calculator
(memory fit, pilots, allocations) is built on top of this later.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from pydantic import ValidationError

from distillery.core.api.backend import Backend
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.ids import RunId, StageName
from distillery.core.api.program import StagePrograms
from distillery.core.run.ledger import cost_usd, round_usd
from distillery.core.run.plan import NodeImageOf, Plan, StageGraph, StagePlacement, StageSpec
from distillery.core.secrets import plaintext_secrets


@dataclass(frozen=True, slots=True)
class PlannerSettings:
    boot_overhead: timedelta = timedelta(minutes=5)
    """Added to every stage for provisioning, image pull and bootstrap."""
    price_margin: Decimal = Decimal("0.10")
    """How far above the cheapest live price each stage's price cap is set (ADR-0031)."""


class PlanningError(Exception):
    """The graph cannot be planned: invalid settings, a stage that cannot take its inputs, or
    no offer fits a stage."""


def _cuda_version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _with_cuda_floor(spec: StageSpec, min_cuda_version: str | None) -> StageSpec:
    """``spec`` needing at least ``min_cuda_version``, on top of any floor it already has."""
    floors = [v for v in (spec.resources.min_cuda_version, min_cuda_version) if v is not None]
    if not floors:
        return spec
    resources = spec.resources.model_copy(
        update={"min_cuda_version": max(floors, key=_cuda_version_key)}
    )
    return spec.model_copy(update={"resources": resources})


def make_plan(
    graph: StageGraph,
    *,
    run_id: RunId,
    images: NodeImageOf,
    backend: Backend,
    programs: StagePrograms,
    settings: PlannerSettings | None = None,
    clock: Clock = system_clock,
) -> Plan:
    settings = settings or PlannerSettings()
    max_session = backend.capabilities.max_session
    placements: dict[StageName, StagePlacement] = {}
    stages: list[StageSpec] = []
    for spec in graph.stages:
        image = images(spec.kind)
        if image is None:
            raise PlanningError(
                f"stage {spec.name!r}: no node image for kind {spec.kind}; "
                f"set node.image or node.images.{spec.kind}"
            )
        spec = _with_cuda_floor(spec, image.min_cuda_version)
        stages.append(spec)
        program = programs.get(spec.kind)
        if program is None:
            raise PlanningError(f"stage {spec.name!r}: no program for kind {spec.kind}")
        if found := plaintext_secrets(spec.params, program.params_model):
            raise PlanningError(
                f"stage {spec.name!r}: secret values in params {', '.join(found)}; give each to "
                "nodes through node.env and write secret://NAME instead (ADR-0051)"
            )
        try:
            params = program.params_model.model_validate(spec.params)
        except ValidationError as error:
            raise PlanningError(f"stage {spec.name!r} has invalid params:\n{error}") from None
        try:
            program.check(params, [graph.stage(need).kind for need in spec.needs])
        except ValueError as error:
            raise PlanningError(f"stage {spec.name!r} cannot run: {error}") from None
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
            image=image.image,
            estimated_duration=duration,
            estimated_cost_usd=cost_usd(offer.price_per_hour, duration),
            max_price_per_hour=round_usd(offer.price_per_hour * (1 + settings.price_margin)),
        )
    return Plan(
        run_id=run_id,
        created_at=clock(),
        graph=graph.model_copy(update={"stages": tuple(stages)}),
        placements=placements,
    )
