"""The ``noop`` stage: checks a setup end to end without doing real work.

It counts steps, saves a checkpoint every few steps, reports a made-up loss, obeys supervisor
commands and writes a small output that lists its inputs. ``distillery selftest`` runs a
two-stage ``noop`` pipeline.
"""

import argparse
import json
import queue
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Final, TextIO

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from distillery.core.api.stage import NonSemantic, StageKind
from distillery.core.stages.protocol import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    Command,
    CommandName,
    Progress,
    StageContext,
)

_STATE_FILE: Final = "state.json"


class NoopParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    steps: int = Field(default=10, ge=1)
    checkpoint_every: int = Field(default=5, ge=1)
    step_seconds: Annotated[float, NonSemantic, Field(ge=0)] = 0.0
    """How long each step takes. Lets a test or a selftest keep a node busy for a while."""


class NoopProgram:
    @property
    def kind(self) -> StageKind:
        return StageKind.NOOP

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
        return [
            sys.executable,
            "-m",
            "distillery.core.stages",
            self.kind.value,
            "--context",
            str(context_file),
        ]


def _read_commands(stdin: TextIO, commands: "queue.Queue[CommandName]") -> None:
    for line in stdin:
        if line.strip():
            try:
                commands.put(Command.model_validate_json(line).command)
            except ValidationError as error:
                print(f"noop: ignoring bad command {line!r}: {error}", file=sys.stderr)


def _emit(message: Progress | CheckpointSaved) -> None:
    print(message.model_dump_json(), flush=True)


def _checkpoint(context: StageContext, step: int) -> None:
    directory = context.checkpoint_dir / f"{step:012d}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / _STATE_FILE).write_text(json.dumps({"step": step}))
    _emit(CheckpointSaved(step=step, path=directory))


def run(context: StageContext, stdin: TextIO) -> int:
    params = NoopParams.model_validate(context.params)
    step = 0
    if context.resume_from is not None:
        step = json.loads((context.resume_from / _STATE_FILE).read_text())["step"]
    commands: queue.Queue[CommandName] = queue.Queue()
    threading.Thread(target=_read_commands, args=(stdin, commands), daemon=True).start()
    decaying = False
    while step < params.steps:
        time.sleep(params.step_seconds)
        step += 1
        _emit(
            Progress(
                step=step,
                total_steps=params.steps,
                metrics={"loss": 1 / step, "decay": float(decaying)},
            )
        )
        while not commands.empty():
            command = commands.get_nowait()
            if command is CommandName.START_DECAY:
                decaying = True
            elif command is CommandName.CHECKPOINT:
                _checkpoint(context, step)
            else:
                _checkpoint(context, step)
                return EXIT_RESUMABLE
        if step % params.checkpoint_every == 0 and step < params.steps:
            _checkpoint(context, step)
    context.output_dir.mkdir(parents=True, exist_ok=True)
    output = {"steps": step, "inputs": sorted(context.inputs)}
    (context.output_dir / "output.json").write_text(json.dumps(output))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="distillery-noop")
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args(argv)
    context = StageContext.model_validate_json(Path(args.context).read_bytes())
    return run(context, sys.stdin)
