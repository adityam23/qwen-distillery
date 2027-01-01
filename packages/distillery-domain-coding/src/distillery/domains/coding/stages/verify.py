"""The ``verify`` stage: judges each solution ``solve`` received on every test of its problem, and
keeps the shortest of those that pass (ADR-0071).

The program of each completion that did not fail is the one the eval suite would score
(``distillery.domains.coding.suite.program``), judged in the sandbox under the problem's limits,
as an eval answer is. Of a problem's passing programs, those that are the same once parsed and
written back out count once, and the ``keep`` with the fewest lines are kept, shortest first; a
problem none of whose programs passes is excluded, with the first failure.

The stage passes the set on without the excluded problems, and adds the solutions kept in
``solutions.jsonl.gz``. It checkpoints the programs judged so far every ``checkpoint_interval``
and when asked to stop, and judges only the others when it resumes.
"""

import ast
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from pydantic import Field

from distillery.core.api import (
    EXIT_RESUMABLE,
    CheckpointedParams,
    FixedDurationParams,
    SandboxParams,
    SandboxPool,
    StageChannel,
    StageContext,
    StageKind,
    WorkLog,
    one_input,
    read_records,
    stage_main,
)
from distillery.domains.coding.asking import Completion
from distillery.domains.coding.judge import Judging, Submission
from distillery.domains.coding.records import Exclusion, Problem, python
from distillery.domains.coding.stages import (
    Judged,
    builder_program,
    input_set,
    record_judged,
    write_set,
)
from distillery.domains.coding.suite import limits, program
from distillery.domains.coding.training import COMPLETIONS_FILE, Solved, write_solutions

UNSOLVED: Final = "no solution was written"


class VerifyParams(FixedDurationParams, CheckpointedParams, SandboxParams):
    keep: int = Field(default=2, ge=1)
    """The most solutions to keep of each problem."""


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.verify", VerifyParams, one_input(StageKind.SOLVE)
)
"""What the ``verify`` entry point names."""


def run(context: StageContext, channel: StageChannel, sandbox: SandboxPool | None = None) -> int:
    params = VerifyParams.model_validate(context.params)
    given = input_set(context)
    problems = {problem.id: problem for problem in given.read_problems(Problem)}
    written = [
        completion
        for completion in read_records(given.root / COMPLETIONS_FILE, Completion)
        if completion.failure is None
    ]
    work = WorkLog(context, channel, Judged, params.checkpoint_interval)
    pending = [
        Submission(
            id=completion.id,
            problem_id=completion.call.problem_id,
            program=python(program(completion.text)),
        )
        for completion in written
        if completion.id not in work.done
    ]
    outcomes = Judging(sandbox or params.sandbox_pool()).judge(
        pending,
        problems,
        lambda submission: limits(problems[submission.problem_id]),
        lambda problem: list(given.read_tests(problem)),
    )
    if record_judged(work, outcomes):
        return EXIT_RESUMABLE
    solutions = rank(written, work.done, params.keep)
    kept = {solution.problem_id for solution in solutions}
    failures = _first_failures(work.done.values())
    excluded = [
        Exclusion(id=problem_id, reason=failures.get(problem_id, UNSOLVED))
        for problem_id in problems
        if problem_id not in kept
    ]
    write_set(given, context.output_dir, channel, [problems[p] for p in sorted(kept)], excluded)
    write_solutions(context.output_dir, solutions)
    return 0


def rank(written: Iterable[Completion], judged: Mapping[str, Judged], keep: int) -> list[Solved]:
    """The ``keep`` shortest distinct passing programs of each problem, in problem order."""
    passing: dict[str, dict[str, Solved]] = {}
    for completion in sorted(written, key=lambda completion: completion.id):
        if not judged[completion.id].passed:
            continue
        source = program(completion.text)
        distinct = passing.setdefault(completion.call.problem_id, {})
        distinct.setdefault(
            _normalised(source),
            Solved(
                id=completion.id,
                problem_id=completion.call.problem_id,
                model=completion.call.model,
                program=source,
                reasoning=completion.reasoning or completion.text,
            ),
        )
    return [
        solution
        for problem_id in sorted(passing)
        for solution in _shortest(passing[problem_id], keep)
    ]


def _shortest(distinct: Mapping[str, Solved], keep: int) -> Sequence[Solved]:
    ordered = sorted(distinct.items(), key=lambda item: (item[0].count("\n"), item[1].id))
    return [solution for _, solution in ordered[:keep]]


def _normalised(source: str) -> str:
    """``source`` parsed and written back out, so that layout and comments do not count; as it
    is when it does not parse."""
    try:
        return ast.unparse(ast.parse(source))
    except SyntaxError:
        return source


def _first_failures(judged: Iterable[Judged]) -> dict[str, str]:
    """Why the first of each problem's failing programs, in id order, failed."""
    failures: dict[str, str] = {}
    for judgement in sorted(judged, key=lambda judgement: judgement.id):
        if not judgement.passed:
            failures.setdefault(judgement.problem_id, f"no solution passes: {judgement.detail}")
    return failures


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-verify"))
