"""Stage programs, and the protocol between a supervisor and its stage process (ADR-0010,
ADR-0037).

- A stage program is found through the ``distillery.stages`` entry-point group, under the name
  of the stage kind it runs.
- The supervisor starts the stage with ``--context <file>``, a JSON ``StageContext``.
- Commands go to the stage's stdin, one JSON ``Command`` per line.
- The stage reports on stdout, one JSON ``StageMessage`` per line. Logs go to stderr.
- Exit code 0: finished, outputs are in ``output_dir``, with the input files the stage reported
  ``Carried``. ``EXIT_RESUMABLE``: checkpointed and exited on request. ``EXIT_QUOTA_SPENT``:
  checkpointed and exited because a teacher's quota is spent. Anything else: a crash.
- Once the stage reports a checkpoint directory, the directory belongs to the supervisor. The
  stage must not change or delete it: the supervisor uploads it while the stage runs on, and
  deletes it once a newer checkpoint is uploaded.
"""

import argparse
import os
import sys
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from importlib.metadata import version
from itertools import batched
from pathlib import Path
from typing import Annotated, Final, Literal, Protocol, TextIO

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from distillery.core.api._model import ApiModel, FrozenModel
from distillery.core.api.stage import NonSemantic, StageKind

EXIT_RESUMABLE: Final = 75
"""``EX_TEMPFAIL``: the stage saved a checkpoint and exited because it was asked to."""
EXIT_QUOTA_SPENT: Final = 76
"""The stage saved a checkpoint and exited because a teacher refuses every request until its
quota resets (``TeacherQuotaError``). The stage ends ``stopped:quota``, for the user to resume."""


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

    def only_input(self) -> Path | None:
        """The outputs of the one stage this one needs, or ``None`` when it needs none. The
        planner has checked the count against the program's ``StageInputs``; more than one
        raises ``ValueError``."""
        if len(self.inputs) > 1:
            raise ValueError(f"expected at most one input stage, got {sorted(self.inputs)}")
        return next(iter(self.inputs.values()), None)


def new_checkpoint(context: StageContext, step: int) -> Path:
    """A new, empty directory for the stage's checkpoint of ``step``, which the stage then
    reports in a ``CheckpointSaved``."""
    directory = context.checkpoint_dir / f"{step:012d}"
    directory.mkdir(parents=True)
    return directory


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
    """What teacher completions the stage received cost, as the provider reported it; report
    each before it is checkpointed. The supervisor adds the reports up by ``source`` and books
    them in the run's ledger at each heartbeat and when the stage ends."""

    type: Literal["teacher_cost"] = "teacher_cost"
    amount_usd: Decimal = Field(ge=0)
    source: str = Field(min_length=1)
    """Who reported the figure, for example the teacher plugin and its models."""


class Carried(ApiModel):
    """Files of the stage's inputs that are outputs of the stage too, at the path they have
    under their input's directory, without being copied there (ADR-0066). The supervisor commits
    them as outputs that stay where they are in the store, so they are never uploaded again, and
    they may be files the stage never downloaded (``StageInputs.unread``). Only the reports of
    the try that exits 0 count."""

    type: Literal["carried"] = "carried"
    paths: tuple[Path, ...] = Field(min_length=1)
    """Paths under a directory of ``StageContext.inputs``."""


CARRIED_PER_MESSAGE: Final = 100
"""The most paths ``StageChannel.carry`` puts in one ``Carried``, which keeps each line of the
protocol well within what the supervisor reads at once."""

StageMessage = Annotated[
    Progress | CheckpointSaved | TeacherCost | Carried, Field(discriminator="type")
]

_MESSAGE: TypeAdapter[StageMessage] = TypeAdapter(StageMessage)


def parse_message(line: str | bytes) -> StageMessage:
    return _MESSAGE.validate_json(line)


@dataclass(frozen=True, slots=True)
class StageInputs:
    """Which stages a stage of a kind may need, whose outputs are its inputs: how many, and of
    which kinds."""

    kinds: frozenset[StageKind] = frozenset()
    least: int = 0
    most: int | None = 0
    """``None`` for any number."""
    unread: tuple[str, ...] = ()
    """``fnmatch`` patterns of the paths of input files, under their input's directory, that the
    stage never reads, so the supervisor does not download them."""

    def check(self, kinds: Sequence[StageKind]) -> None:
        """Raises ``ValueError`` unless a stage may need stages of ``kinds``."""
        if len(kinds) < self.least or (self.most is not None and len(kinds) > self.most):
            most = "any number of" if self.most is None else f"at most {self.most}"
            raise ValueError(
                f"needs {len(kinds)} stages; it takes at least {self.least} and {most}"
            )
        if wrong := sorted({str(kind) for kind in kinds if kind not in self.kinds}):
            allowed = ", ".join(sorted(self.kinds)) or "none"
            raise ValueError(f"cannot take the outputs of {', '.join(wrong)} (takes {allowed})")


NO_INPUTS: Final = StageInputs()


def one_input(kind: StageKind, *, unread: tuple[str, ...] = ()) -> StageInputs:
    """Exactly one stage of ``kind``, of whose outputs the stage never reads those ``unread``
    matches."""
    return StageInputs(frozenset({kind}), least=1, most=1, unread=unread)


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

    @property
    def inputs(self) -> StageInputs:
        """Which stages a stage of the kind may need, and which of their files it never
        reads."""
        ...

    def estimate_duration(self, params: BaseModel) -> timedelta:
        """How long the stage is expected to run with ``params``, without node start-up."""
        ...

    def check(self, params: BaseModel, inputs: Sequence[StageKind]) -> None:
        """Raises ``ValueError`` when a stage with ``params`` that needs stages of the kinds
        ``inputs`` cannot run, so the planner refuses the graph before anything is spent."""
        ...

    def command(self, context_file: Path) -> list[str]:
        """The command line that runs the stage with the given context file, in the node image
        of the stage's kind."""
        ...


def _runs_anywhere(_params: BaseModel, _inputs: Sequence[StageKind]) -> None:
    """Refuses no params with any inputs the stage takes."""


@dataclass(frozen=True)
class ModuleProgram[P: BaseModel]:
    """A ``StageProgram`` whose stage process runs ``module`` with the interpreter that runs the
    caller, which on a node is the image's."""

    module: str
    implementation_version: str
    params_model: type[P]
    estimate: Callable[[P], timedelta]
    """How long the stage runs with the params the planner validated, without node start-up."""
    inputs: StageInputs
    check_params: Callable[[P, Sequence[StageKind]], None] = _runs_anywhere
    """Raises ``ValueError`` when the params the planner validated cannot run with stages of the
    kinds given as inputs, for what their model cannot check alone."""

    def estimate_duration(self, params: BaseModel) -> timedelta:
        return self.estimate(self._own(params))

    def check(self, params: BaseModel, inputs: Sequence[StageKind]) -> None:
        self.inputs.check(inputs)
        self.check_params(self._own(params), inputs)

    def _own(self, params: BaseModel) -> P:
        if not isinstance(params, self.params_model):
            raise TypeError(f"expected {self.params_model.__name__}, got {type(params).__name__}")
        return params

    def command(self, context_file: Path) -> list[str]:
        return [sys.executable, "-m", self.module, "--context", str(context_file)]


class FixedDurationParams(FrozenModel):
    """Settings of a stage whose duration the config states, for planning its cost."""

    estimated_duration: Annotated[timedelta, NonSemantic, Field(gt=timedelta(0))] = timedelta(
        minutes=30
    )
    """How long the stage is expected to run, without node start-up."""


def fixed_duration_program[P: FixedDurationParams](
    module: str,
    implementation_version: str,
    params_model: type[P],
    inputs: StageInputs,
    check_params: Callable[[P, Sequence[StageKind]], None] = _runs_anywhere,
) -> ModuleProgram[P]:
    """The program of a stage whose process runs ``module`` and whose params state its
    duration."""
    return ModuleProgram(
        module=module,
        implementation_version=implementation_version,
        params_model=params_model,
        estimate=lambda params: params.estimated_duration,
        inputs=inputs,
        check_params=check_params,
    )


class CheckpointedParams(FrozenModel):
    """Settings of a stage that checkpoints the work it has done as it goes (``WorkLog``)."""

    checkpoint_interval: Annotated[timedelta, NonSemantic, Field(gt=timedelta(0))] = timedelta(
        minutes=10
    )
    """How long the stage works between checkpoints, at most the work a lost node loses."""


def require_release(distribution: str, needed: str) -> None:
    """Raises ``RuntimeError`` unless the installed release of ``distribution``, without its
    local version label, is ``needed``: an engine stage checks at start that its image holds the
    release its implementation version names."""
    installed = version(distribution).partition("+")[0]
    if installed != needed:
        raise RuntimeError(f"the image has {distribution} {installed}; this stage needs {needed}")


type StagePrograms = Mapping[StageKind, StageProgram]
"""The program of each stage kind. Each process builds it once, at its entry point, and passes it
to everything that runs stages."""


type StageRun = Callable[[StageContext, "StageChannel"], int]
"""Runs a stage in its context, talking to the supervisor through the channel; returns the stage
process's exit code."""


def stage_main(run: StageRun, argv: Sequence[str], *, prog: str) -> int:
    """Run a stage process: read the ``StageContext`` the file named by ``--context`` in
    ``argv`` holds, and run the stage with a channel on the process's stdin and stdout."""
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args(argv)
    context = StageContext.model_validate_json(Path(args.context).read_bytes())
    return run(context, StageChannel(sys.stdin, protocol_stdout()))


def protocol_stdout() -> TextIO:
    """A stream on the process's stdout for the stage's reports. File descriptor 1 is pointed
    at stderr, so whatever the stage's libraries print goes to the log, not to the
    supervisor."""
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return protocol


class StageChannel:
    """The stage process's side of the protocol: commands read from ``stdin`` in the background,
    reports written to ``stdout``. The one command there is, ``checkpoint_and_exit``, stops the
    stage."""

    def __init__(self, stdin: TextIO, stdout: TextIO) -> None:
        self._stdout = stdout
        self._stop = threading.Event()
        threading.Thread(target=self._read, args=(stdin,), daemon=True).start()

    def report(self, message: StageMessage) -> None:
        print(message.model_dump_json(), file=self._stdout, flush=True)

    def carry(self, paths: Iterable[Path]) -> None:
        """Report ``paths`` ``Carried``, ``CARRIED_PER_MESSAGE`` at a time."""
        for batch in batched(paths, CARRIED_PER_MESSAGE):
            self.report(Carried(paths=batch))

    def stop_requested(self) -> bool:
        """Whether the supervisor has asked the stage to checkpoint and exit. Once it has, this
        stays true. Never blocks."""
        return self._stop.is_set()

    def _read(self, stdin: TextIO) -> None:
        for line in stdin:
            if line.strip():
                try:
                    Command.model_validate_json(line)
                except ValidationError as error:
                    print(f"ignoring bad command {line!r}: {error}", file=sys.stderr)
                else:
                    self._stop.set()
