"""The confirmed plan of a run: its stage graph, node images and prices (ADR-0004, ADR-0031,
ADR-0037).

Budget allocation is added with the budget calculator (ADR-0011).
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import CUDA_VERSION_PATTERN, Offer, ResourceRequirement
from distillery.core.api.ids import NAME_PATTERN, RunId, StageName
from distillery.core.api.stage import StageKind


class NodeImage(ApiModel):
    """An image stage nodes run, and the CUDA UMD version its GPU code needs of the node's
    host."""

    image: str = Field(min_length=1)
    """The image, pinned by digest."""
    min_cuda_version: str | None = Field(default=None, pattern=CUDA_VERSION_PATTERN)
    """The CUDA version, as ``major.minor``, the image was built for. A node whose host has an
    older CUDA UMD version cannot run it. ``None`` for an image that does not use the GPU."""


type NodeImageOf = Callable[[StageKind], NodeImage | None]
"""The node image stages of a kind run, or ``None`` if none is set for the kind."""


class StageSpec(ApiModel):
    """One stage of a plan."""

    name: StageName = Field(pattern=NAME_PATTERN)
    kind: StageKind
    params: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    """The stage's resolved settings, as JSON."""
    needs: tuple[StageName, ...] = ()
    """Stages whose outputs this stage consumes."""
    resources: ResourceRequirement = ResourceRequirement(gpu_count=0)
    """What one node for this stage needs. The planner adds the CUDA floor of the stage's node
    image."""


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


class StagePlacement(ApiModel):
    """Where a stage was priced, what it is expected to cost, and what may be spent on it."""

    offer: Offer
    """The live offer the stage was priced at when the plan was made."""
    image: str = Field(min_length=1)
    """The node image the stage runs, pinned by digest, so the whole run and any replay of it
    use the same one."""
    estimated_duration: timedelta
    estimated_cost_usd: Decimal = Field(ge=0)
    max_price_per_hour: Decimal = Field(ge=0)
    """The price cap. The watcher never provisions an offer dearer than this (ADR-0031)."""


class Plan(ApiModel):
    """The plan the user confirmed. Written once to ``runs/<run_id>/plan.json``."""

    schema_version: Literal[2] = 2
    """2 since each stage records its own node image (ADR-0037)."""
    run_id: RunId = Field(pattern=NAME_PATTERN)
    created_at: datetime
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
