from pathlib import Path

import pytest

from distillery.core.api import DATASET_FILE
from distillery.core.testing import stage_context
from distillery.engines.axolotl.config import TRAINER_PLUGIN, axolotl_config
from distillery.engines.axolotl.params import TrainSftParams
from distillery.engines.axolotl.testing import (
    DATASET_COMMIT,
    MODEL_COMMIT,
    sft_params,
    staged_sft_params,
)


def _config(tmp_path: Path, resume_from: Path | None = None) -> dict[str, object]:
    params = TrainSftParams.model_validate(sft_params(max_examples=20))
    context = stage_context(tmp_path, resume_from=resume_from)
    return axolotl_config(params, context, tmp_path / "scratch")


def test_pins_the_model_and_takes_the_first_examples_of_the_pinned_data_file(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    assert config["base_model"] == "Qwen/Qwen3.5-9B"
    assert config["revision_of_model"] == MODEL_COMMIT
    assert config["datasets"] == [
        {
            "path": "nvidia/Nemotron-SFT-Competitive-Programming-v2",
            "revision": DATASET_COMMIT,
            "data_files": "data/exercism.jsonl",
            "split": "train[:20]",
            "type": "chat_template",
            "field_messages": "messages",
            "roles_to_train": ["assistant"],
        }
    ]
    assert config["dataset_prepared_path"] == str(tmp_path / "scratch" / "prepared")


def test_takes_the_first_chats_of_the_dataset_stage_it_needs(tmp_path: Path) -> None:
    params = TrainSftParams.model_validate(staged_sft_params(max_examples=20))
    context = stage_context(tmp_path, inputs={"chats": tmp_path / "chats"})
    assert axolotl_config(params, context, tmp_path / "scratch")["datasets"] == [
        {
            "path": str(tmp_path / "chats" / DATASET_FILE),
            "ds_type": "json",
            "split": "train[:20]",
            "type": "chat_template",
            "field_messages": "messages",
            "roles_to_train": ["assistant"],
        }
    ]


def test_without_a_hub_dataset_or_an_input_there_is_nothing_to_train_on(tmp_path: Path) -> None:
    params = TrainSftParams.model_validate(staged_sft_params())
    with pytest.raises(ValueError, match="needs a dataset stage"):
        axolotl_config(params, stage_context(tmp_path), tmp_path / "scratch")


def test_forks_no_workers_to_tokenize_or_load_batches(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config["dataset_num_proc"] == 0
    assert config["dataloader_num_workers"] == 0


def test_checkpoints_go_to_the_stage_and_are_never_deleted(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config["output_dir"] == str(tmp_path / "ckpt")
    assert config["save_total_limit"] is None
    assert config["resume_from_checkpoint"] is None
    assert config["auto_resume_from_checkpoints"] is False


def test_resumes_from_the_given_checkpoint(tmp_path: Path) -> None:
    config = _config(tmp_path, resume_from=tmp_path / "resume")
    assert config["resume_from_checkpoint"] == str(tmp_path / "resume")


def test_trains_with_the_distillery_plugin_whose_module_exists(tmp_path: Path) -> None:
    assert _config(tmp_path)["plugins"] == [TRAINER_PLUGIN]
    module, _, name = TRAINER_PLUGIN.rpartition(".")
    source = Path(__file__).parents[1] / "src" / Path(*module.split("."))
    assert f"class {name}(" in source.with_suffix(".py").read_text()
