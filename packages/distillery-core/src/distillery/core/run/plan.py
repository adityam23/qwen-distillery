"""The confirmed plan of a run and its stage graph (ADR-0004).

Pricing, placement and budget allocation are added with the planner.
"""

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.backend import ResourceRequirement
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


class Plan(ApiModel):
    """The plan the user confirmed. Written once to ``runs/<run_id>/plan.json``."""

    schema_version: Literal[1] = 1
    run_id: RunId = Field(pattern=NAME_PATTERN)
    created_at: datetime
    graph: StageGraph
