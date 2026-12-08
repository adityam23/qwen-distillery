"""Stage programs, and the protocol between a supervisor and its stage process (ADR-0010,
ADR-0037).

- A stage program is found through the ``distillery.stages`` entry-point group, under the name
  of the stage kind it runs.
- The supervisor starts the stage with ``--context <file>``, a JSON ``StageContext``.
- Commands go to the stage's stdin, one JSON ``Command`` per line.
- The stage reports on stdout, one JSON ``StageMessage`` per line. Logs go to stderr.
- Exit code 0: finished, outputs are in ``output_dir``. ``EXIT_RESUMABLE``: checkpointed and
  exited on request. Anything else: a crash.
- Once the stage reports a checkpoint directory, the directory belongs to the supervisor. The
  stage must not change or delete it: the supervisor uploads it while the stage runs on, and
  deletes it once a newer checkpoint is uploaded.
"""

import argparse
import queue
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Protocol, TextIO

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from distillery.core.api._model import ApiModel
from distillery.core.api.stage import StageKind

EXIT_RESUMABLE: Final = 75
"""``EX_TEMPFAIL``: the stage saved a checkpoint and exited because it was asked to."""


class StageContext(ApiModel):
    params: dict[str, JsonValue]
    inputs: dict[str, Path]
    """Downloaded outputs of each stage this one needs, by stage name."""
    output_dir: Path
    """Where the stage writes its outputs. It exists and is empty when the stage process starts,
    so a crashed try leaves nothing behind."""
    checkpoint_dir: Path
    """Where the stage saves checkpoints, one subdirectory per checkpoint."""
    resume_from: Path | None = None
    """A checkpoint directory to continue from."""


class CommandName(StrEnum):
    CHECKPOINT_AND_EXIT = "checkpoint_and_exit"


class Command(ApiModel):
    command: CommandName


class Progress(ApiModel):
    type: Literal["progress"] = "progress"
    step: int = Field(ge=0)
    metrics: dict[str, float] = Field(default_factory=dict[str, float])


class CheckpointSaved(ApiModel):
    """A complete checkpoint is in ``path``; the supervisor uploads it."""

    type: Literal["checkpoint"] = "checkpoint"
    step: int = Field(ge=0)
    path: Path


class TeacherCost(ApiModel):
    """What the teacher completions the stage received since its last report cost, as the
    provider reported it; the supervisor books it in the run's ledger."""

    type: Literal["teacher_cost"] = "teacher_cost"
    amount_usd: Decimal = Field(ge=0)
    source: str = Field(min_length=1)
    """Who reported the figure, for example the teacher plugin and its models."""


StageMessage = Annotated[Progress | CheckpointSaved | TeacherCost, Field(discriminator="type")]

_MESSAGE: TypeAdapter[StageMessage] = TypeAdapter(StageMessage)


def parse_message(line: str | bytes) -> StageMessage:
    return _MESSAGE.validate_json(line)


class StageProgram(Protocol):
    """How the core plans a stage kind and starts its process on a node."""

    @property
    def implementation_version(self) -> str:
        """The version of the stage's runtime: changes whenever the program's results could
        change, including when the engine or libraries it runs change. Part of the stage key,
        which leaves out the node image (ADR-0004)."""
        ...

    @property
    def params_model(self) -> type[BaseModel]:
        """Validates the stage's settings from the plan, and marks non-semantic ones."""
        ...

    def estimate_duration(self, params: BaseModel) -> timedelta:
        """How long the stage is expected to run with ``params``, without node start-up."""
        ...

    def command(self, context_file: Path) -> list[str]:
        """The command line that runs the stage with the given context file, in the node image
        of the stage's kind."""
        ...


@dataclass(frozen=True)
class ModuleProgram[P: BaseModel]:
    """A ``StageProgram`` whose stage process runs ``module`` with the interpreter that runs the
    caller, which on a node is the image's."""

    module: str
    implementation_version: str
    params_model: type[P]
    estimate: Callable[[P], timedelta]
    """How long the stage runs with the params the planner validated, without node start-up."""

    def estimate_duration(self, params: BaseModel) -> timedelta:
        if not isinstance(params, self.params_model):
            raise TypeError(f"expected {self.params_model.__name__}, got {type(params).__name__}")
        return self.estimate(params)

    def command(self, context_file: Path) -> list[str]:
        return [sys.executable, "-m", self.module, "--context", str(context_file)]


type StagePrograms = Mapping[StageKind, StageProgram]
"""The program of each stage kind. Each process builds it once, at its entry point, and passes it
to everything that runs stages."""


def read_context(argv: Sequence[str], *, prog: str) -> StageContext:
    """The ``StageContext`` in the file named by ``--context`` in a stage process's arguments."""
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args(argv)
    return StageContext.model_validate_json(Path(args.context).read_bytes())


class StageChannel:
    """The stage process's side of the protocol: commands read from ``stdin`` in the background,
    reports written to ``stdout``."""

    def __init__(self, stdin: TextIO, stdout: TextIO) -> None:
        self._stdout = stdout
        self._commands: queue.Queue[CommandName] = queue.Queue()
        threading.Thread(target=self._read, args=(stdin,), daemon=True).start()

    def report(self, message: StageMessage) -> None:
        print(message.model_dump_json(), file=self._stdout, flush=True)

    def stop_requested(self) -> bool:
        """Whether the supervisor asked the stage to checkpoint and exit since this was last
        called. Never blocks."""
        try:
            return self._commands.get_nowait() is CommandName.CHECKPOINT_AND_EXIT
        except queue.Empty:
            return False

    def _read(self, stdin: TextIO) -> None:
        for line in stdin:
            if line.strip():
                try:
                    self._commands.put(Command.model_validate_json(line).command)
                except ValidationError as error:
                    print(f"ignoring bad command {line!r}: {error}", file=sys.stderr)
