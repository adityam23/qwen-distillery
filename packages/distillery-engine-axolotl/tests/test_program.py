from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from distillery.core.api import StageKind
from distillery.core.testing import check_engine_image, check_stage_entry_point
from distillery.engines.axolotl import runtime
from distillery.engines.axolotl.params import TrainSftParams
from distillery.engines.axolotl.program import AXOLOTL_VERSION, PROGRAM
from distillery.engines.axolotl.testing import sft_params, staged_sft_params


def test_entry_point_names_the_program() -> None:
    check_stage_entry_point(StageKind.TRAIN_SFT, PROGRAM)


def test_implementation_version_names_the_axolotl_release() -> None:
    assert PROGRAM.implementation_version.endswith(f"+axolotl-{AXOLOTL_VERSION}")


def test_the_engine_image_holds_that_axolotl_release() -> None:
    check_engine_image("engine-axolotl", f"docker.io/axolotlai/axolotl:{AXOLOTL_VERSION}-")


def test_command_runs_the_runtime_module() -> None:
    command = PROGRAM.command(Path("/x/context.json"))
    assert command[1:] == ["-m", runtime.__name__, "--context", "/x/context.json"]


def test_estimate_is_startup_plus_time_per_example() -> None:
    params = TrainSftParams.model_validate(
        sft_params(
            max_examples=100,
            num_epochs=2,
            estimated_startup="PT10M",
            estimated_seconds_per_example=1.5,
        )
    )
    assert PROGRAM.estimate_duration(params) == timedelta(minutes=10, seconds=300)


@pytest.mark.parametrize(
    "override",
    [
        {"base_model_revision": "main"},
        {"dataset_revision": "A" * 40},
        {"max_examples": 0},
        {"lora_target_modules": []},
        {"dataset_file": None},
        {"dataset": None},
    ],
)
def test_rejects_unpinned_or_empty_settings(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TrainSftParams.model_validate(sft_params() | override)


def test_trains_on_its_hub_dataset_or_on_the_chats_of_a_dataset_stage() -> None:
    hub = TrainSftParams.model_validate(sft_params())
    staged = TrainSftParams.model_validate(staged_sft_params())
    PROGRAM.check(hub, [])
    PROGRAM.check(staged, [StageKind.DATASET])
    with pytest.raises(ValueError, match="so it takes no Hub dataset"):
        PROGRAM.check(hub, [StageKind.DATASET])
    with pytest.raises(ValueError, match="has nothing to train on"):
        PROGRAM.check(staged, [])
    with pytest.raises(ValueError, match="cannot take the outputs of publish"):
        PROGRAM.check(staged, [StageKind.PUBLISH])
    with pytest.raises(ValueError, match="at most 1"):
        PROGRAM.check(staged, [StageKind.DATASET] * 2)
