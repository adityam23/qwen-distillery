"""Samples and a stand-in for Axolotl, for tests of the ``train_sft`` stage."""

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import JsonValue

from distillery.engines.axolotl.control import attached_control

MODEL_COMMIT: Final = "a" * 40
DATASET_COMMIT: Final = "b" * 40


def sft_params(**overrides: JsonValue) -> dict[str, JsonValue]:
    """The settings of a small ``train_sft`` stage, as a plan holds them, with ``overrides``."""
    params: dict[str, JsonValue] = {
        "base_model": "Qwen/Qwen3.5-9B",
        "base_model_revision": MODEL_COMMIT,
        "chat_template": "qwen3_5",
        "dataset": "nvidia/Nemotron-SFT-Competitive-Programming-v2",
        "dataset_revision": DATASET_COMMIT,
        "dataset_file": "data/exercism.jsonl",
        "max_examples": 500,
    }
    return params | overrides


def staged_sft_params(**overrides: JsonValue) -> dict[str, JsonValue]:
    """The settings of ``sft_params`` without the Hub dataset, for a stage that trains on the
    chats of the ``dataset`` stage it needs."""
    return {
        name: value
        for name, value in sft_params(**overrides).items()
        if name not in ("dataset", "dataset_revision", "dataset_file")
    }


ADAPTER_FILES: Final = ("adapter_config.json", "adapter_model.safetensors")
"""The files ``FakeAxolotl`` saves at the end of training, as Axolotl saves a LoRA adapter."""


class FakeAxolotl:
    """Trains like Axolotl with the distillery plugin, without a model: it reads the config,
    drives the attached training control through ``steps`` optimizer steps, saves
    ``checkpoint-<step>`` directories every ``save_steps``, and saves the adapter in the
    config's ``output_dir`` at the end, even when stopped early."""

    def __init__(self, steps: int) -> None:
        self.steps = steps
        self.config: dict[str, Any] = {}
        self.stopped_at: int | None = None

    def __call__(self, config_file: Path) -> None:
        self.config = yaml.safe_load(config_file.read_text())
        output_dir = Path(self.config["output_dir"])
        control = attached_control()
        for step in range(1, self.steps + 1):
            control.logged(step, {"loss": 1 / step})
            stop = control.step_ended()
            if stop or step % self.config["save_steps"] == 0:
                checkpoint = output_dir / f"checkpoint-{step}"
                checkpoint.mkdir(parents=True)
                control.saved(step, checkpoint)
            if stop:
                self.stopped_at = step
                break
        for name in ADAPTER_FILES:
            (output_dir / name).write_text(name)
