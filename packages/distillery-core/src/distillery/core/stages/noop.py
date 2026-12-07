"""The ``noop`` stage: checks a setup end to end without doing real work.

It counts steps, saves a checkpoint every few steps, reports a made-up loss, obeys supervisor
commands and writes a small output that lists its inputs. ``distillery selftest`` runs a
two-stage ``noop`` pipeline. The core registers it under the ``distillery.stages`` entry-point
group like any stage plugin, and it runs as ``python -m distillery.core.stages.noop``.
"""

import json
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Final, TextIO

from pydantic import BaseModel, Field

from distillery.core.api import FrozenModel
from distillery.core.api.program import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    CommandName,
    Progress,
    StageChannel,
    StageContext,
    read_context,
)
from distillery.core.api.stage import NonSemantic

_STATE_FILE: Final = "state.json"
_MODULE: Final = "distillery.core.stages.noop"


class NoopParams(FrozenModel):
    steps: int = Field(default=10, ge=1)
    checkpoint_every: int = Field(default=5, ge=1)
    step_seconds: Annotated[float, NonSemantic, Field(ge=0)] = 0.0
    """How long each step takes. Lets a test or a selftest keep a node busy for a while."""


class NoopProgram:
    @property
    def implementation_version(self) -> str:
        return "1"

    @property
    def params_model(self) -> type[BaseModel]:
        return NoopParams

    def estimate_duration(self, params: BaseModel) -> timedelta:
        if not isinstance(params, NoopParams):
            raise TypeError(f"expected NoopParams, got {type(params).__name__}")
        return timedelta(seconds=params.steps * params.step_seconds)

    def command(self, context_file: Path) -> list[str]:
        return [sys.executable, "-m", _MODULE, "--context", str(context_file)]


PROGRAM: Final = NoopProgram()
"""What the ``noop`` entry point names."""


def _checkpoint(channel: StageChannel, context: StageContext, step: int) -> None:
    directory = context.checkpoint_dir / f"{step:012d}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / _STATE_FILE).write_text(json.dumps({"step": step}))
    channel.report(CheckpointSaved(step=step, path=directory))


def run(context: StageContext, stdin: TextIO, stdout: TextIO) -> int:
    params = NoopParams.model_validate(context.params)
    step = 0
    if context.resume_from is not None:
        step = json.loads((context.resume_from / _STATE_FILE).read_text())["step"]
    channel = StageChannel(stdin, stdout)
    while step < params.steps:
        time.sleep(params.step_seconds)
        step += 1
        channel.report(Progress(step=step, metrics={"loss": 1 / step}))
        if channel.command() is CommandName.CHECKPOINT_AND_EXIT:
            _checkpoint(channel, context, step)
            return EXIT_RESUMABLE
        if step % params.checkpoint_every == 0 and step < params.steps:
            _checkpoint(channel, context, step)
    context.output_dir.mkdir(parents=True, exist_ok=True)
    output = {"steps": step, "inputs": sorted(context.inputs)}
    (context.output_dir / "output.json").write_text(json.dumps(output))
    return 0


def main(argv: list[str]) -> int:
    return run(read_context(argv, prog="distillery-noop"), sys.stdin, sys.stdout)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
