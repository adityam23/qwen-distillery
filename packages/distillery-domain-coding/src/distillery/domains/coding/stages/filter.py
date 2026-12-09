"""The ``filter`` stage: checks each candidate in the sandbox and sets its Python time limit
(ADR-0042, ADR-0049).

Each problem's validator is compiled, and up to ``references`` of its source's Python solutions
run on all its tests under ``reference_seconds`` per test. Then:

- A problem whose validator does not compile, or none of whose references pass, is excluded.
- When the source states a time limit, the Python limit is that limit times one factor for the
  whole set: the ``quantile`` of the fastest passing reference's time over the source's limit,
  across the problems with one, and never below 1. A problem whose fastest reference is slower
  than its Python limit is excluded. One without references is kept, marked unchecked.
- When the source states none, the limit is the source's time multiplier times the slowest
  passing reference's time, as the ICPC package format derives it; without a reference, the
  problem is excluded.

Every limit is at least ``min_time_seconds``. Asked to stop, the stage checkpoints the
references judged so far and judges only the others when it resumes.
"""

import math
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Final

from pydantic import Field

from distillery.core.api import (
    EXIT_RESUMABLE,
    PluginGroup,
    PluginSection,
    Progress,
    SandboxPool,
    StageChannel,
    StageContext,
)
from distillery.core.api.stage import NonSemantic
from distillery.domains.coding.judge import Judging, Limits, Submission
from distillery.domains.coding.records import (
    Candidate,
    Exclusion,
    Language,
    Problem,
    ProblemBase,
    Program,
)
from distillery.domains.coding.stages import (
    BuilderParams,
    Done,
    builder_program,
    checkpoint,
    input_set,
    main,
    node_plugin,
    resumed,
    write_set,
)


class FilterParams(BuilderParams):
    sandbox: Annotated[PluginSection, NonSemantic]
    """The sandbox plugin the references and validators run in."""
    quantile: float = Field(default=0.9, gt=0, le=1)
    references: int = Field(default=3, ge=1)
    """The most of a problem's references to run."""
    reference_seconds: float = Field(default=30.0, gt=0)
    """How long a reference may take per test before it fails."""
    min_time_seconds: float = Field(default=1.0, gt=0)


PROGRAM: Final = builder_program("distillery.domains.coding.stages.filter", FilterParams)
"""What the ``filter`` entry point names."""


class Judged(Done):
    """How one reference did: ``id`` is ``<problem id>#<number>``."""

    problem_id: str
    passed: bool
    detail: str
    seconds: float


def run(context: StageContext, channel: StageChannel, sandbox: SandboxPool | None = None) -> int:
    params = FilterParams.model_validate(context.params)
    if sandbox is None:
        sandbox = node_plugin(SandboxPool, PluginGroup.SANDBOXES, params.sandbox)
    given = input_set(context)
    candidates = list(given.read_problems(Candidate))
    judging = Judging(sandbox)
    broken = judging.compile_validators({c.id: c.judge for c in candidates})
    judged = resumed(context, Judged)
    pending = [
        submission
        for submission in _submissions(candidates, params.references)
        if submission.problem_id not in broken and submission.id not in judged
    ]
    memory = {candidate.id: candidate.memory_bytes for candidate in candidates}
    outcomes = judging.judge(
        pending,
        {candidate.id: candidate for candidate in candidates},
        lambda submission: Limits(params.reference_seconds, memory[submission.problem_id]),
        lambda problem: list(given.read_tests(problem)),
    )
    for submission, outcome in outcomes:
        judged[submission.id] = Judged(
            id=submission.id,
            problem_id=submission.problem_id,
            passed=outcome.passed,
            detail=outcome.detail,
            seconds=outcome.seconds,
        )
        channel.report(Progress(step=len(judged)))
        if channel.stop_requested():
            checkpoint(context, channel, judged)
            return EXIT_RESUMABLE
    problems, excluded = decide(candidates, broken, judged.values(), params)
    write_set(given, context.output_dir, problems, excluded)
    return 0


def decide(
    candidates: Sequence[Candidate],
    broken: Mapping[str, str],
    judged: Iterable[Judged],
    params: FilterParams,
) -> tuple[list[Problem], list[Exclusion]]:
    """The problems kept, with their Python time limits, and those excluded."""
    passed: dict[str, list[float]] = {}
    failed: dict[str, str] = {}
    for reference in sorted(judged, key=lambda reference: reference.id):
        if reference.passed:
            passed.setdefault(reference.problem_id, []).append(reference.seconds)
        else:
            failed.setdefault(reference.problem_id, reference.detail)
    factor = _factor(candidates, passed, params.quantile)
    problems: list[Problem] = []
    excluded: list[Exclusion] = []
    for candidate in candidates:
        times = passed.get(candidate.id, [])
        reason = _rejection(candidate, broken, failed, times, factor)
        if reason is not None:
            excluded.append(Exclusion(id=candidate.id, reason=reason))
            continue
        problems.append(
            Problem(
                **candidate.model_dump(include=set(ProblemBase.model_fields)),
                time_seconds=max(params.min_time_seconds, _limit(candidate, times, factor)),
                reference_checked=bool(times),
            )
        )
    return problems, excluded


def _factor(
    candidates: Sequence[Candidate], passed: Mapping[str, Sequence[float]], quantile: float
) -> float:
    """How much longer than a stated source limit a Python answer may take."""
    ratios = sorted(
        min(passed[candidate.id]) / candidate.source_time_seconds
        for candidate in candidates
        if candidate.source_time_seconds is not None and candidate.id in passed
    )
    if not ratios:
        return 1.0
    return max(1.0, ratios[math.ceil(quantile * len(ratios)) - 1])


def _limit(candidate: Candidate, times: Sequence[float], factor: float) -> float:
    if candidate.source_time_seconds is not None:
        return candidate.source_time_seconds * factor
    return candidate.time_multiplier * max(times)


def _rejection(
    candidate: Candidate,
    broken: Mapping[str, str],
    failed: Mapping[str, str],
    times: Sequence[float],
    factor: float,
) -> str | None:
    if candidate.id in broken:
        return f"output validator does not compile: {broken[candidate.id]}"
    if not times and candidate.id in failed:
        return f"no Python reference passes: {failed[candidate.id]}"
    if candidate.source_time_seconds is None:
        return None if times else "no time limit, and no Python reference to derive one"
    limit = candidate.source_time_seconds * factor
    if times and min(times) > limit:
        return f"fastest Python reference takes {min(times):.2f} s, over the {limit:.2f} s limit"
    return None


def _submissions(candidates: Iterable[Candidate], references: int) -> list[Submission]:
    return [
        Submission(
            id=f"{candidate.id}#{number}",
            problem_id=candidate.id,
            program=program,
        )
        for candidate in candidates
        for number, program in enumerate(_python(candidate.references)[:references])
    ]


def _python(programs: Iterable[Program]) -> list[Program]:
    return [program for program in programs if program.language is Language.PYTHON]


if __name__ == "__main__":
    sys.exit(main(run, sys.argv[1:], prog="distillery-filter"))
