"""The stages that build the coding eval set, ``collect``, ``generate``, ``agree``, ``filter``
and ``publish`` (ADR-0043, ADR-0049, ADR-0054, ADR-0055), and the training set, ``select``,
``solve``, ``verify``, ``summarise`` and ``dataset`` (ADR-0070, ADR-0071), and what they share.

``collect`` reads the sources and ``select`` a dataset; each of the others reads the set of the
one stage before it, which the planner checks. Each writes its own set in its output directory, in
the layout of ``distillery.domains.coding.layout``; the training stages add their own files to it
(``distillery.domains.coding.training``), and ``dataset`` writes only the training set.
``collect``, ``generate``, ``agree``, ``filter``, ``solve``, ``verify`` and ``summarise``
checkpoint the work they have done in a ``WorkLog``, with the tests ``collect`` and ``agree`` have
written, and do only the rest when they resume; ``publish``, ``select`` and ``dataset`` start
over. A stage carries the tests it does not write from its input (``Carried``), so they stay
where the stage that wrote them stored them (ADR-0066).
"""

import random
from collections.abc import Callable, Iterable, Sequence
from itertools import chain, zip_longest
from pathlib import Path
from typing import Final, Protocol

from distillery.core.api import (
    Done,
    FixedDurationParams,
    ModuleProgram,
    StageChannel,
    StageContext,
    StageInputs,
    WorkLog,
    fixed_duration_program,
)
from distillery.domains.coding.judge import Outcome, Submission
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Candidate, Exclusion, ProblemBase

IMPLEMENTATION_VERSION: Final = "2"
"""The revision of the builder stages; changes whenever a stage's output could change."""


def builder_program[P: FixedDurationParams](
    module: str, params_model: type[P], inputs: StageInputs
) -> ModuleProgram[P]:
    """The program of a builder stage whose process runs ``module``."""
    return fixed_duration_program(module, IMPLEMENTATION_VERSION, params_model, inputs)


def input_set(context: StageContext) -> SetFiles:
    """The set of the one stage this one needs."""
    given = context.only_input()
    if given is None:
        raise ValueError("expected one input stage, got none")
    return SetFiles(given)


class Stratified(Protocol):
    """A problem as ``balanced_order`` takes it."""

    @property
    def id(self) -> str: ...

    @property
    def source(self) -> str: ...

    @property
    def difficulty(self) -> str: ...


def balanced_order(problems: Iterable[Stratified], seed: int) -> list[str]:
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
    """The candidates kept and those excluded: each that teachers write nothing for kept as it
    is, and each other as ``decide`` gives it, or excluded for the reason it gives."""
    kept: list[Candidate] = []
    excluded: list[Exclusion] = []
    for candidate in candidates:
        made = decide(candidate) if candidate.needs_teachers else candidate
        if isinstance(made, str):
            excluded.append(Exclusion(id=candidate.id, reason=made))
        else:
            kept.append(made)
    return kept, excluded


def write_set(
    given: SetFiles,
    output_dir: Path,
    channel: StageChannel,
    problems: Sequence[ProblemBase],
    excluded: Iterable[Exclusion],
) -> None:
    """Write ``problems``, in id order, carrying their tests from ``given`` unless the stage
    wrote them already, and the problems ``given`` excluded together with ``excluded``."""
    output = SetFiles(output_dir)
    output.write_problems(problems)
    channel.carry(
        given.tests_file(problem.id)
        for problem in problems
        if not output.tests_file(problem.id).exists()
    )
    output.write_excluded(sorted([*given.read_excluded(), *excluded], key=lambda e: e.id))


class Judged(Done):
    """How a submission did: ``id`` is the submission's."""

    problem_id: str
    passed: bool
    detail: str
    seconds: float


def record_judged(work: WorkLog[Judged], outcomes: Iterable[tuple[Submission, Outcome]]) -> bool:
    """Record each of ``outcomes`` in ``work`` as it comes; ``True`` when the stage was asked to
    stop, which it then has checkpointed."""
    for submission, outcome in outcomes:
        work.record(
            Judged(
                id=submission.id,
                problem_id=submission.problem_id,
                passed=outcome.passed,
                detail=outcome.detail,
                seconds=outcome.seconds,
            )
        )
        if work.stop_requested():
            return True
    return False
