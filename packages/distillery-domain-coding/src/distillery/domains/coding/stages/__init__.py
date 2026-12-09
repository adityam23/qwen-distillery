"""The stages that build the coding eval set: ``collect``, ``generate``, ``agree``, ``filter``
and ``publish`` (ADR-0043, ADR-0049, ADR-0054, ADR-0055), and what they share.

``collect`` reads the sources; the others read the set their one input holds. Each writes its
own set in its output directory, in the layout of ``distillery.domains.coding.layout``.
``generate``, ``agree`` and ``filter`` checkpoint the work they have done, as ``Done`` records,
with the tests ``agree`` has written, and do only the rest when they resume; ``collect`` and
``publish`` start over.
"""

import os
import random
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import timedelta
from itertools import chain, zip_longest
from pathlib import Path
from typing import Annotated, Final, cast

from pydantic import Field

from distillery.core.api import (
    CheckpointSaved,
    EnvironmentSecrets,
    FrozenModel,
    ModuleProgram,
    PluginGroup,
    PluginSection,
    StageContext,
    build_plugin,
)
from distillery.core.api.program import StageChannel, read_context
from distillery.core.api.stage import NonSemantic
from distillery.domains.coding.layout import SetFiles, read_records, write_records
from distillery.domains.coding.records import Candidate, Exclusion, ProblemBase, TestKind


class BuilderParams(FrozenModel):
    """What every builder stage takes."""

    estimated_duration: Annotated[timedelta, NonSemantic, Field(gt=timedelta(0))] = timedelta(
        minutes=30
    )
    """How long the stage is expected to run, for planning its cost."""


IMPLEMENTATION_VERSION: Final = "2"
"""The revision of the builder stages; changes whenever a stage's output could change."""

_DONE_FILE: Final = "done.jsonl.gz"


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


def node_plugin[T](
    protocol: type[T],  # noqa: ARG001
    group: PluginGroup,
    section: PluginSection,
) -> T:
    """The plugin ``section`` names, built with secrets from the node's environment
    (ADR-0051), as the ``protocol`` it implements in ``group``."""
    return cast(T, build_plugin(group, section, EnvironmentSecrets(os.environ)))


class Done(FrozenModel):
    """A piece of work a stage checkpoints, such as a judged reference: ``id`` is unique among
    the stage's work."""

    id: str


def resumed[D: Done](
    context: StageContext, model: type[D], written: SetFiles | None = None
) -> dict[str, D]:
    """The work done before the checkpoint the stage resumes from, by id. The tests the
    checkpoint holds are restored to ``written``, when given."""
    if context.resume_from is None:
        return {}
    if written is not None:
        shutil.copytree(SetFiles(context.resume_from).tests_dir, written.tests_dir)
    return {done.id: done for done in read_records(context.resume_from / _DONE_FILE, model)}


def checkpoint(
    context: StageContext,
    channel: StageChannel,
    done: Mapping[str, Done],
    written: SetFiles | None = None,
) -> None:
    """Save the work done in a checkpoint, whose step is how much there is, and report it.
    The tests the stage has written to ``written``, when given, are saved with it."""
    directory = context.checkpoint_dir / f"{len(done):012d}"
    write_records(directory / _DONE_FILE, [done[key] for key in sorted(done)])
    if written is not None:
        written.tests_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(written.tests_dir, SetFiles(directory).tests_dir)
    channel.report(CheckpointSaved(step=len(done), path=directory))


def balanced_order(problems: Iterable[ProblemBase], seed: int) -> list[str]:
    """The ids of ``problems``, taken in turn from each source and difficulty, each in a seeded
    order, so that any prefix is as balanced as it can be."""
    shuffle = random.Random(seed)
    strata: dict[tuple[str, str], list[str]] = {}
    for problem in sorted(problems, key=lambda problem: problem.id):
        strata.setdefault((problem.source, problem.difficulty), []).append(problem.id)
    for ids in strata.values():
        shuffle.shuffle(ids)
    turns = zip_longest(*(strata[key] for key in sorted(strata)))
    return [problem for problem in chain.from_iterable(turns) if problem is not None]


def decide_generated(
    candidates: Iterable[Candidate], decide: Callable[[Candidate], Candidate | str]
) -> tuple[list[Candidate], list[Exclusion]]:
    """The candidates kept and those excluded: each with official tests kept as it is, and each
    other as ``decide`` gives it, or excluded for the reason it gives."""
    kept: list[Candidate] = []
    excluded: list[Exclusion] = []
    for candidate in candidates:
        made = candidate if candidate.tests is TestKind.OFFICIAL else decide(candidate)
        if isinstance(made, str):
            excluded.append(Exclusion(id=candidate.id, reason=made))
        else:
            kept.append(made)
    return kept, excluded


def write_set(
    given: SetFiles,
    output_dir: Path,
    problems: Sequence[ProblemBase],
    excluded: Iterable[Exclusion],
) -> None:
    """Write ``problems``, in id order, with their tests from ``given`` unless the stage wrote
    them already, and the problems ``given`` excluded together with ``excluded``."""
    output = SetFiles(output_dir)
    output.write_problems(problems)
    output.tests_dir.mkdir(parents=True, exist_ok=True)
    for problem in problems:
        if not output.tests_file(problem.id).exists():
            shutil.copyfile(given.tests_file(problem.id), output.tests_file(problem.id))
    output.write_excluded(sorted([*given.read_excluded(), *excluded], key=lambda e: e.id))


type Run = Callable[[StageContext, StageChannel], int]
"""Runs a stage in its context, talking to the supervisor through the channel; returns the stage
process's exit code."""


def main(run: Run, argv: Sequence[str], *, prog: str) -> int:
    """Run a builder stage process with the arguments ``argv``."""
    return run(read_context(argv, prog=prog), StageChannel(sys.stdin, sys.stdout))
