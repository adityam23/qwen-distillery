import subprocess
import sys
from collections.abc import Sequence
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path

import pytest

from distillery.core.api import (
    NO_INPUTS,
    FixedDurationParams,
    StageInputs,
    StageKind,
    fixed_duration_program,
    new_checkpoint,
    one_input,
    require_release,
)
from distillery.core.testing import stage_context


def _refuse_long(params: FixedDurationParams, inputs: Sequence[StageKind]) -> None:
    if params.estimated_duration > timedelta(hours=len(inputs)):
        raise ValueError("too long")


def test_a_fixed_duration_program_estimates_what_its_params_state() -> None:
    program = fixed_duration_program("some.module", "7", FixedDurationParams, NO_INPUTS)
    assert program.implementation_version == "7"
    assert program.estimate_duration(FixedDurationParams()) == timedelta(minutes=30)
    stated = FixedDurationParams(estimated_duration=timedelta(hours=2))
    assert program.estimate_duration(stated) == timedelta(hours=2)


def test_a_program_checks_its_inputs_then_its_params() -> None:
    program = fixed_duration_program(
        "m", "1", FixedDurationParams, one_input(StageKind.COLLECT), _refuse_long
    )
    program.check(FixedDurationParams(), [StageKind.COLLECT])
    with pytest.raises(ValueError, match="needs 0 stages; it takes at least 1 and at most 1"):
        program.check(FixedDurationParams(), [])
    with pytest.raises(ValueError, match="too long"):
        program.check(
            FixedDurationParams(estimated_duration=timedelta(hours=2)), [StageKind.COLLECT]
        )


@pytest.mark.parametrize(
    ("inputs", "kinds", "error"),
    [
        (NO_INPUTS, [], None),
        (NO_INPUTS, [StageKind.NOOP], "needs 1 stages; it takes at least 0 and at most 0"),
        (one_input(StageKind.AGREE), [StageKind.AGREE], None),
        (one_input(StageKind.AGREE), [StageKind.FILTER], "cannot take the outputs of filter"),
        (StageInputs(frozenset({StageKind.NOOP}), most=None), [StageKind.NOOP] * 3, None),
        (StageInputs(frozenset({StageKind.EVAL}), least=2, most=None), [], "any number of"),
    ],
)
def test_stage_inputs_bound_the_count_and_kinds(
    inputs: StageInputs, kinds: list[StageKind], error: str | None
) -> None:
    if error is None:
        inputs.check(kinds)
    else:
        with pytest.raises(ValueError, match=error):
            inputs.check(kinds)


def test_only_input_is_the_one_stage_needed_or_none(tmp_path: Path) -> None:
    assert stage_context(tmp_path).only_input() is None
    assert stage_context(tmp_path, inputs={"a": tmp_path / "a"}).only_input() == tmp_path / "a"
    two = stage_context(tmp_path, inputs={"a": tmp_path / "a", "b": tmp_path / "b"})
    with pytest.raises(ValueError, match=r"at most one input stage, got \['a', 'b'\]"):
        two.only_input()


def test_new_checkpoint_is_an_empty_directory_per_step(tmp_path: Path) -> None:
    context = stage_context(tmp_path)
    directory = new_checkpoint(context, 7)
    assert directory == tmp_path / "ckpt" / "000000000007"
    assert directory.is_dir()
    assert not any(directory.iterdir())
    with pytest.raises(FileExistsError):
        new_checkpoint(context, 7)


def test_protocol_stdout_keeps_library_output_off_the_reports() -> None:
    script = (
        "from distillery.core.api import protocol_stdout\n"
        "reports = protocol_stdout()\n"
        "print('library noise')\n"
        "print('report', file=reports, flush=True)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    assert result.stdout == "report\n"
    assert "library noise" in result.stderr


def test_require_release_refuses_any_other_release() -> None:
    installed = version("pydantic")
    require_release("pydantic", installed)
    with pytest.raises(RuntimeError, match=f"the image has pydantic {installed}; .* needs 0.0.1"):
        require_release("pydantic", "0.0.1")
