"""The protocol between a supervisor and its stage process (ADR-0010).

- The supervisor starts the stage with ``--context <file>``, a JSON ``StageContext``.
- Commands go to the stage's stdin, one JSON ``Command`` per line.
- The stage reports on stdout, one JSON ``StageMessage`` per line. Logs go to stderr.
- Exit code 0: finished, outputs are in ``output_dir``. ``EXIT_RESUMABLE``: checkpointed and
  exited on request. Anything else: a crash.
- Once the stage reports a checkpoint directory, the directory belongs to the supervisor. The
  stage must not change or delete it: the supervisor uploads it while the stage runs on, and
  deletes it once a newer checkpoint is uploaded.
"""

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import Field, JsonValue, TypeAdapter

from distillery.core.api._model import ApiModel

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


StageMessage = Annotated[Progress | CheckpointSaved, Field(discriminator="type")]

_MESSAGE: TypeAdapter[Progress | CheckpointSaved] = TypeAdapter(StageMessage)


def parse_message(line: str | bytes) -> Progress | CheckpointSaved:
    return _MESSAGE.validate_json(line)
