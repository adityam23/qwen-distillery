from typing import Annotated

from pydantic import BaseModel

from distillery.core.api import NonSemantic, StageKind
from distillery.core.run import semantic_params, stage_key


class Inner(BaseModel):
    seed: int
    log_every: Annotated[int, NonSemantic] = 10


class Params(BaseModel):
    steps: int
    verbosity: Annotated[int, NonSemantic] = 1
    inner: Inner = Inner(seed=0)
    stages: list[Inner] = []
    extra: dict[str, Inner] = {}


def _key(params: Params, inputs: tuple[str, ...] = ("h1", "h2")) -> str:
    return stage_key(StageKind.NOOP, params, inputs, "1", "sha256:abc")


def test_non_semantic_fields_are_dropped_at_any_depth() -> None:
    params = Params(steps=3, stages=[Inner(seed=1)], extra={"x": Inner(seed=2)})
    assert semantic_params(params) == {
        "steps": 3,
        "inner": {"seed": 0},
        "stages": [{"seed": 1}],
        "extra": {"x": {"seed": 2}},
    }


def test_key_ignores_non_semantic_settings_and_input_order() -> None:
    base = _key(Params(steps=3))
    assert _key(Params(steps=3, verbosity=5, inner=Inner(seed=0, log_every=1))) == base
    assert _key(Params(steps=3), ("h2", "h1")) == base
    assert len(base) == 64


def test_key_changes_with_anything_semantic() -> None:
    base = _key(Params(steps=3))
    assert _key(Params(steps=4)) != base
    assert _key(Params(steps=3, inner=Inner(seed=1))) != base
    assert _key(Params(steps=3), ("h1",)) != base
    assert stage_key(StageKind.EVAL, Params(steps=3), ("h1", "h2"), "1", "sha256:abc") != base
    assert stage_key(StageKind.NOOP, Params(steps=3), ("h1", "h2"), "2", "sha256:abc") != base
    assert stage_key(StageKind.NOOP, Params(steps=3), ("h1", "h2"), "1", "sha256:def") != base
