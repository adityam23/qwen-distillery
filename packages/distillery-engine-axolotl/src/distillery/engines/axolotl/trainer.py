# pyright: basic, reportMissingImports=false, reportMissingModuleSource=false
"""Axolotl and transformers glue of the ``train_sft`` stage (ADR-0038).

Imports Axolotl, so it only runs in the engine image. The decisions are
made by ``TrainingControl``; this module only forwards the trainer's events to it.
"""

from importlib.metadata import version
from pathlib import Path
from typing import Any

from transformers import TrainerCallback
from transformers.trainer_utils import PREFIX_CHECKPOINT_DIR

from axolotl.cli.args import TrainerCliArgs
from axolotl.cli.config import load_cfg
from axolotl.cli.train import do_train
from axolotl.integrations.base import BasePlugin
from distillery.engines.axolotl.control import TrainingControl, attached_control
from distillery.engines.axolotl.program import AXOLOTL_VERSION


class DistilleryCallback(TrainerCallback):
    """Forwards the trainer's logs, step ends and checkpoint saves to a ``TrainingControl``."""

    def __init__(self, training: TrainingControl) -> None:
        self._training = training

    def on_log(self, _args: Any, state: Any, _control: Any, logs: Any = None, **_kwargs: Any):
        self._training.logged(state.global_step, logs or {})

    def on_step_end(self, _args: Any, _state: Any, control: Any, **_kwargs: Any):
        if self._training.step_ended():
            control.should_save = True
            control.should_training_stop = True

    def on_save(self, args: Any, state: Any, _control: Any, **_kwargs: Any):
        step = state.global_step
        self._training.saved(step, Path(args.output_dir) / f"{PREFIX_CHECKPOINT_DIR}-{step}")


class DistilleryPlugin(BasePlugin):
    """Adds ``DistilleryCallback``, on the attached training control, to Axolotl's trainer."""

    def add_callbacks_post_trainer(self, cfg: Any, trainer: Any) -> list[Any]:
        del cfg, trainer
        return [DistilleryCallback(attached_control())]


def train_with_axolotl(config_file: Path) -> None:
    """Trains with the Axolotl config in ``config_file``, in this process."""
    installed = version("axolotl")
    if installed != AXOLOTL_VERSION:
        raise RuntimeError(f"the image has Axolotl {installed}; this stage needs {AXOLOTL_VERSION}")
    do_train(load_cfg(str(config_file)), TrainerCliArgs())
