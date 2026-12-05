import pytest
from pydantic import ValidationError

from distillery.core.api import StageKind, StageName
from distillery.core.run import Plan, StageGraph, StageSpec

FIRST, SECOND = StageName("first"), StageName("second")


def _spec(name: str, *needs: str) -> StageSpec:
    return StageSpec(
        name=StageName(name), kind=StageKind.NOOP, needs=tuple(StageName(n) for n in needs)
    )


def test_successors_follow_edges() -> None:
    graph = StageGraph(stages=(_spec("a"), _spec("b", "a"), _spec("c", "a"), _spec("d", "b")))
    assert [s.name for s in graph.successors(StageName("a"))] == ["b", "c"]
    assert graph.successors(StageName("d")) == ()
    with pytest.raises(KeyError):
        graph.successors(StageName("zzz"))


@pytest.mark.parametrize(
    ("stages", "message"),
    [
        ((_spec("a"), _spec("a")), "duplicate"),
        ((_spec("b", "a"), _spec("a")), "not listed before"),
        ((_spec("a", "a"),), "not listed before"),
        ((), "at least 1"),
    ],
)
def test_invalid_graphs_are_rejected(stages: tuple[StageSpec, ...], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        StageGraph(stages=stages)


@pytest.mark.parametrize("name", ["Upper", "has space", "-leading", "a/b", ""])
def test_names_must_be_store_safe(name: str) -> None:
    with pytest.raises(ValidationError):
        _spec(name)


def test_plan_round_trips_through_json(plan: Plan) -> None:
    assert Plan.model_validate_json(plan.model_dump_json()) == plan
    assert plan.graph.stage(SECOND).needs == (FIRST,)
