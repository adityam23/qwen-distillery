"""The confirmed plan of a run: its stage graph, node image and prices (ADR-0004, ADR-0027).

Budget allocation is added with the budget calculator (ADR-0011).
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import Offer, ResourceRequirement
from distillery.core.api.ids import NAME_PATTERN, RunId, StageName
from distillery.core.api.stage import StageKind


class StageSpec(ApiModel):
    """One stage of a plan."""

    name: StageName = Field(pattern=NAME_PATTERN)
    kind: StageKind
    params: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    """The stage's resolved settings, as JSON."""
    needs: tuple[StageName, ...] = ()
    """Stages whose outputs this stage consumes."""
    resources: ResourceRequirement = ResourceRequirement(gpu_count=0)
    """What one node for this stage needs. Filled in by the planner."""
    placement_group: str | None = None
    """Stages in the same group run one after another on the same node. ``None`` means a node
    of its own."""


class StageGraph(ApiModel):
    """A directed acyclic graph of stages.

    Stages are listed in an order where every stage comes after the stages it needs, which
    also rules out cycles.
    """

    stages: tuple[StageSpec, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_graph(self) -> Self:
        seen: set[StageName] = set()
        for stage in self.stages:
            if stage.name in seen:
                raise ValueError(f"duplicate stage name {stage.name!r}")
            for need in stage.needs:
                if need not in seen:
                    raise ValueError(
                        f"stage {stage.name!r} needs {need!r}, which is not listed before it"
                    )
            seen.add(stage.name)
        return self

    def stage(self, name: StageName) -> StageSpec:
        for stage in self.stages:
            if stage.name == name:
                return stage
        raise KeyError(name)

    def successors(self, name: StageName) -> tuple[StageSpec, ...]:
        """The stages that need ``name``, in graph order."""
        self.stage(name)
        return tuple(s for s in self.stages if name in s.needs)


class StagePlacement(ApiModel):
    """Where a stage was priced, what it is expected to cost, and what may be spent on it."""

    offer: Offer
    """The live offer the stage was priced at when the plan was made."""
    estimated_duration: timedelta
    estimated_cost_usd: Decimal = Field(ge=0)
    max_price_per_hour: Decimal = Field(ge=0)
    """Pre-approved limit. The watcher never provisions an offer dearer than this (ADR-0027)."""


class Plan(ApiModel):
    """The plan the user confirmed. Written once to ``runs/<run_id>/plan.json``."""

    schema_version: Literal[1] = 1
    run_id: RunId = Field(pattern=NAME_PATTERN)
    created_at: datetime
    image: str = Field(min_length=1)
    """The node image, pinned by digest, for every stage of the run. It is part of every
    stage key, so the whole run and any replay of it use the same one."""
    graph: StageGraph
    placements: dict[StageName, StagePlacement]

    @model_validator(mode="after")
    def _check_placements(self) -> Self:
        names = {s.name for s in self.graph.stages}
        if set(self.placements) != names:
            raise ValueError("the plan must place every stage, and only its stages")
        return self

    @property
    def estimated_cost_usd(self) -> Decimal:
        return sum((p.estimated_cost_usd for p in self.placements.values()), Decimal(0))
