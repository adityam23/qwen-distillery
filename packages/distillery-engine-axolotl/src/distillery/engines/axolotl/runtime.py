"""The ``train_sft`` stage process: ``python -m distillery.engines.axolotl.runtime --context
<file>`` (ADR-0038).

It writes the Axolotl config, trains, and leaves the trained adapter in the output directory.
Asked to checkpoint and exit, it saves a checkpoint, stops training and exits with
``EXIT_RESUMABLE``. Axolotl itself is only imported by ``main``, in the engine image.
"""

import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final, TextIO

import yaml

from distillery.core.api import EXIT_RESUMABLE, StageChannel, StageContext, read_context
from distillery.engines.axolotl.config import axolotl_config
from distillery.engines.axolotl.control import TrainingControl, attached
from distillery.engines.axolotl.params import TrainSftParams

CONFIG_FILE: Final = "axolotl.yaml"

type Train = Callable[[Path], None]
"""Trains with the Axolotl config in the file at the path."""


def run(context: StageContext, stdin: TextIO, stdout: TextIO, train: Train) -> int:
    """Trains the stage in ``context`` with ``train``, reading commands from ``stdin`` and
    reporting on ``stdout``. Returns the stage process's exit code."""
    params = TrainSftParams.model_validate(context.params)
    control = TrainingControl(StageChannel(stdin, stdout))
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


def protocol_stdout() -> TextIO:
    """A stream on the process's stdout for the stage's reports. File descriptor 1 is pointed
    at stderr, so whatever Axolotl and its libraries print goes to the log, not to the
    supervisor."""
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return protocol


def main(argv: list[str]) -> int:
    context = read_context(argv, prog="distillery-axolotl")
    stdout = protocol_stdout()
    from distillery.engines.axolotl.trainer import train_with_axolotl

    return run(context, sys.stdin, stdout, train_with_axolotl)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
