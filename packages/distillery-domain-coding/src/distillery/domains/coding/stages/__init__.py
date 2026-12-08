"""The stages that build the coding eval set: ``collect``, ``filter`` and ``publish`` (ADR-0043,
ADR-0049), and what they share.

``collect`` reads the sources; the others read the set their one input holds. Each writes its
own set in its output directory, in the layout of ``distillery.domains.coding.layout``.
``filter`` checkpoints what it has judged when asked to stop; ``collect`` and ``publish`` start
over.
"""

import sys
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Annotated, Final

from pydantic import Field

from distillery.core.api import FrozenModel, ModuleProgram, StageContext
from distillery.core.api.program import StageChannel, read_context
from distillery.core.api.stage import NonSemantic
from distillery.domains.coding.layout import SetFiles


class BuilderParams(FrozenModel):
    """What every builder stage takes."""

    estimated_duration: Annotated[timedelta, NonSemantic, Field(gt=timedelta(0))] = timedelta(
        minutes=30
    )
    """How long the stage is expected to run, for planning its cost."""


IMPLEMENTATION_VERSION: Final = "1"
"""The revision of the builder stages; changes whenever a stage's output could change."""


def builder_program[P: BuilderParams](module: str, params_model: type[P]) -> ModuleProgram[P]:
    """The program of a builder stage whose process runs ``module``."""
    return ModuleProgram(
        module=module,
        implementation_version=IMPLEMENTATION_VERSION,
        params_model=params_model,
        estimate=lambda params: params.estimated_duration,
    )


def input_set(context: StageContext) -> SetFiles:
    """The set the stage's one input holds."""
    if len(context.inputs) != 1:
        raise ValueError(f"expected one input stage, got {sorted(context.inputs)}")
    return SetFiles(next(iter(context.inputs.values())))


type Run = Callable[[StageContext, StageChannel], int]
"""Runs a stage in its context, talking to the supervisor through the channel; returns the stage
process's exit code."""


def main(run: Run, argv: Sequence[str], *, prog: str) -> int:
    """Run a builder stage process with the arguments ``argv``."""
    return run(read_context(argv, prog=prog), StageChannel(sys.stdin, sys.stdout))
