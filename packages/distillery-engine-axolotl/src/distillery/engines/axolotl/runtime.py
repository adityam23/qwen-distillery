"""The ``train_sft`` stage process: ``python -m distillery.engines.axolotl.runtime --context
<file>`` (ADR-0038).

It writes the Axolotl config, trains, and leaves the trained adapter in the output directory.
Asked to checkpoint and exit, it saves a checkpoint, stops training and exits with
``EXIT_RESUMABLE``. Axolotl itself is only imported when the module runs, in the engine image.
"""

import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

import yaml

from distillery.core.api import EXIT_RESUMABLE, StageChannel, StageContext, stage_main
from distillery.engines.axolotl.config import axolotl_config
from distillery.engines.axolotl.control import TrainingControl, attached
from distillery.engines.axolotl.params import TrainSftParams

CONFIG_FILE: Final = "axolotl.yaml"

type Train = Callable[[Path], None]
"""Trains with the Axolotl config in the file at the path."""


def run(context: StageContext, channel: StageChannel, train: Train) -> int:
    """Trains the stage in ``context`` with ``train``, talking to the supervisor through
    ``channel``. Returns the stage process's exit code."""
    params = TrainSftParams.model_validate(context.params)
    control = TrainingControl(channel)
    with tempfile.TemporaryDirectory(prefix="distillery-axolotl-") as scratch:
        config_file = Path(scratch) / CONFIG_FILE
        config = axolotl_config(params, context, Path(scratch))
        config_file.write_text(yaml.safe_dump(config))  # pyright: ignore[reportUnknownMemberType]
        with attached(control):
            train(config_file)
    if control.stop_requested:
        return EXIT_RESUMABLE
    _move_files(context.checkpoint_dir, context.output_dir)
    return 0


def _move_files(source: Path, destination: Path) -> None:
    """Moves the files directly in ``source``, the trained adapter and tokenizer that Axolotl
    saves at the end, to ``destination``. The checkpoint subdirectories stay with the
    supervisor."""
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        if path.is_file():
            path.replace(destination / path.name)


def _run_with_axolotl(context: StageContext, channel: StageChannel) -> int:
    from distillery.engines.axolotl.trainer import train_with_axolotl

    return run(context, channel, train_with_axolotl)


if __name__ == "__main__":
    sys.exit(stage_main(_run_with_axolotl, sys.argv[1:], prog="distillery-axolotl"))
