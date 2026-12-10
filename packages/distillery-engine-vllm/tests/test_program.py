from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

from distillery.core.api import FrozenModel, Plugin, PluginGroup, StageKind
from distillery.core.testing import (
    WordDomain,
    check_engine_image,
    check_stage_entry_point,
)
from distillery.core.testing.entry_points import fake_entry_points
from distillery.engines.vllm import runtime
from distillery.engines.vllm.params import EvalParams
from distillery.engines.vllm.program import PROGRAM, VLLM_VERSION
from distillery.engines.vllm.testing import eval_params


def test_entry_point_names_the_program() -> None:
    check_stage_entry_point(StageKind.EVAL, PROGRAM)


def test_implementation_version_names_the_vllm_release() -> None:
    assert PROGRAM.implementation_version.endswith(f"+vllm-{VLLM_VERSION}")


def test_the_engine_image_holds_that_vllm_release() -> None:
    check_engine_image("engine-vllm", f"docker.io/vllm/vllm-openai:v{VLLM_VERSION}-")


def test_stage_process_is_the_runtime_module() -> None:
    assert PROGRAM.command(Path("/c.json"))[1:3] == ["-m", runtime.__name__]


@pytest.fixture
def words_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Installs the ``WordDomain`` as the ``words`` domain plugin."""
    plugin = Plugin(FrozenModel, lambda _: WordDomain())
    fake_entry_points(monkeypatch, [(PluginGroup.DOMAINS, "words", plugin)])


@pytest.mark.usefixtures("words_domain")
@pytest.mark.parametrize("inputs", [[], [StageKind.TRAIN_SFT]])
def test_scores_a_suite_of_its_domain_with_at_most_one_adapter(inputs: list[StageKind]) -> None:
    PROGRAM.check(EvalParams.model_validate(eval_params()), inputs)


@pytest.mark.usefixtures("words_domain")
@pytest.mark.parametrize(
    ("override", "inputs", "error"),
    [
        ({"suite": "fixed"}, [], r"no eval suite 'fixed' \(it has \['words'\]\)"),
        ({}, [StageKind.TRAIN_SFT, StageKind.TRAIN_SFT], "at most 1"),
        ({}, [StageKind.NOOP], "cannot take the outputs of noop"),
    ],
)
def test_refuses_at_plan_time_what_cannot_run(
    override: dict[str, JsonValue], inputs: list[StageKind], error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        PROGRAM.check(EvalParams.model_validate(eval_params(**override)), inputs)


def test_thinking_is_on_unless_turned_off() -> None:
    assert EvalParams.model_validate(eval_params()).thinking


def test_max_tokens_has_no_default() -> None:
    params = eval_params()
    del params["max_tokens"]
    with pytest.raises(ValidationError, match="max_tokens"):
        EvalParams.model_validate(params)


@pytest.mark.parametrize(
    "override",
    [
        {"base_model_revision": "main"},
        {"suite": ""},
        {"max_tokens": 0},
        {"samples": 0},
        {"temperature": -1},
        {"top_p": 0},
        {"top_p": 1.5},
        {"top_k": 0},
        {"checkpoint_interval": 0},
    ],
)
def test_rejects_unpinned_or_empty_settings(override: dict[str, JsonValue]) -> None:
    with pytest.raises(ValidationError):
        EvalParams.model_validate(eval_params(**override))
