"""The ``agree`` stage: runs what ``generate`` had teachers write, and keeps the generated tests
the solutions agree on, and the checker of each problem with official tests that needs one
(ADR-0042, ADR-0055, ADR-0057, ADR-0059).

For each problem whose tests are generated, one problem at a time:

1. The generator runs once for each index up to ``GENERATED_TESTS``, with a seed derived from
   the problem's id, under ``kit_seconds``. An index whose run fails gives no test.
2. The input validator reads each input under ``kit_seconds``; an input it does not accept
   gives no test.
3. Each of the source's accepted solutions and each generated solution runs on the problem's
   samples, under the source's time limit, or ``assumed_time_seconds`` when it states none,
   times the factor of its language. Those that pass every sample vote. A function-call
   problem's solutions run through the harness (``distillery.domains.coding.harness``).
4. Each voter runs on each input, under the same limit. A voter that fails on an input, by
   timing out, crashing or writing too much, casts no answer for it.
5. An input becomes a test when at least ``MIN_SOLUTIONS`` voters answered it and the problem's
   judge accepts every answer against the first voter's, which becomes the test's answer.

A problem is excluded when it has no generated kit, when fewer than
``MIN_SOLUTIONS`` solutions pass the samples, or when fewer than ``min_tests`` inputs become
tests, in which case the reason says how many runs of the generator and of the input validator
failed, with the first failure. A kept problem's tests are its samples and then its generated
tests, and its references are its Python voters, which ``filter`` then calibrates its time limit
with.

A problem with official tests that needs a checker gets as its judge the first checker
``generate`` had written, in order, that compiles and accepts every official answer as an
output; it is excluded when none does. Any other problem with official tests is passed on
unchanged.

The stage checkpoints the problems it has finished, with the tests it wrote for them, every
``checkpoint_interval`` and when asked to stop, and does only the rest when it resumes.
"""

import hashlib
import sys
from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import Field

from distillery.core.api import (
    EXIT_RESUMABLE,
    CheckpointedParams,
    Done,
    FixedDurationParams,
    SandboxParams,
    SandboxPool,
    StageChannel,
    StageContext,
    StageKind,
    WorkLog,
    one_input,
    stage_main,
)
from distillery.domains.coding.generation import GENERATED_TESTS
from distillery.domains.coding.harness import runnable
from distillery.domains.coding.judge import (
    VALIDATE_LIMITS,
    Check,
    Judging,
    Limits,
    Ran,
    Run,
    Submission,
)
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import (
    MIN_SOLUTIONS,
    Candidate,
    Exclusion,
    Generation,
    Language,
    Program,
    Solution,
    Test,
    ValidatorJudge,
    python,
)
from distillery.domains.coding.stages import (
    builder_program,
    decide_generated,
    input_set,
    write_set,
)

GENERATED_INPUT_BYTES: Final = 256 * 2**20
"""The largest input a generator may print, and the largest answer a voter may give."""


class AgreeParams(FixedDurationParams, CheckpointedParams, SandboxParams):
    cpp_time_factor: float = Field(default=2.0, gt=0)
    """How many times the source's time limit a C++ solution may take per test."""
    python_time_factor: float = Field(default=5.0, gt=0)
    """How many times the source's time limit a Python solution may take per test."""
    assumed_time_seconds: float = Field(default=2.0, gt=0)
    """The time limit the factors multiply when the source states none."""
    kit_seconds: float = Field(default=10.0, gt=0)
    """How long the generator and the input validator may take per input."""
    min_tests: int = Field(default=20, ge=1, le=GENERATED_TESTS)
    """The fewest generated tests a kept problem has."""


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.agree", AgreeParams, one_input(StageKind.GENERATE)
)
"""What the ``agree`` entry point names."""


class Agreed(Done):
    """How one problem went: ``id`` is the problem's. ``failure`` says why it is excluded;
    when it is ``None``, the stage wrote its tests."""

    references: tuple[Program, ...]
    failure: str | None
    checker: ValidatorJudge | None = None
    """The checker kept as the judge of a problem with official tests that needs one."""


def run(context: StageContext, channel: StageChannel, sandbox: SandboxPool | None = None) -> int:
    params = AgreeParams.model_validate(context.params)
    sandbox = sandbox or params.sandbox_pool()
    given = input_set(context)
    output = SetFiles(context.output_dir)
    candidates = list(given.read_problems(Candidate))
    work = WorkLog(context, channel, Agreed, params.checkpoint_interval, files=output.tests_dir)
    for candidate in candidates:
        if not candidate.needs_teachers or candidate.id in work.done:
            continue
        agreeing = _Agreeing(Judging(sandbox), params, given, output)
        work.record(agreeing.agree(candidate))
        if work.stop_requested():
            return EXIT_RESUMABLE
    problems, excluded = decide(candidates, work.done)
    write_set(given, context.output_dir, channel, problems, excluded)
    return 0


def decide(
    candidates: Sequence[Candidate], agreed: Mapping[str, Agreed]
) -> tuple[list[Candidate], list[Exclusion]]:
    """The candidates kept, those with generated tests with their references and those that
    needed a checker with it as their judge, and those excluded."""

    def references(candidate: Candidate) -> Candidate | str:
        outcome = agreed[candidate.id]
        if outcome.failure is not None:
            return outcome.failure
        if outcome.checker is not None:
            return candidate.model_copy(
                update={"judge": outcome.checker, "checkers": (), "needs_checker": False}
            )
        return candidate.model_copy(update={"references": outcome.references})

    return decide_generated(candidates, references)


def _seed(problem_id: str) -> int:
    """The seed a problem's generator runs with: the same on every run of the stage."""
    return int.from_bytes(hashlib.sha256(problem_id.encode()).digest()[:4])


class _Agreeing:
    """Makes one problem's tests with ``judging``, which is the problem's own, so the programs
    compiled for one problem are not held through the others."""

    def __init__(
        self, judging: Judging, params: AgreeParams, given: SetFiles, output: SetFiles
    ) -> None:
        self._judging = judging
        self._params = params
        self._given = given
        self._output = output

    def agree(self, candidate: Candidate) -> Agreed:
        """Make the candidate's tests, write them, and say how it went."""
        if candidate.needs_checker:
            return self._checked(candidate)
        made = self._tests(candidate)
        if isinstance(made, str):
            return Agreed(id=candidate.id, references=(), failure=made)
        tests, voters = made
        self._output.write_tests(candidate.id, tests)
        references = tuple(python(v.source) for v in voters if v.language is Language.PYTHON)
        return Agreed(id=candidate.id, references=references, failure=None)

    def _checked(self, candidate: Candidate) -> Agreed:
        """The first of the candidate's checkers that accepts every official answer. Each checker
        judges under a key of its own, so that each is compiled as a validator of its own."""
        tests = list(self._given.read_tests(candidate.id))
        failures: list[str] = []
        for number, checker in enumerate(candidate.checkers):
            key = f"{candidate.id}#{number}"
            checks = [Check(test.name, key, test, test.answer.encode()) for test in tests]
            verdicts = self._judging.check(checks, {key: checker})
            rejected = next((f"{key}: {why}" for key, why in verdicts.items() if why), None)
            if rejected is None:
                return Agreed(id=candidate.id, references=(), failure=None, checker=checker)
            failures.append(f"{checker.written_by} rejects {rejected}")
        reason = f"no checker accepts every official answer: {'; '.join(failures)}"
        return Agreed(id=candidate.id, references=(), failure=reason)

    def _tests(self, candidate: Candidate) -> tuple[list[Test], list[Program]] | str:
        """The candidate's tests and the solutions that voted on them, or why it is excluded."""
        generation = candidate.generation
        if generation is None:
            return "no generated test kit"
        stated = candidate.source_time_seconds or self._params.assumed_time_seconds
        factors = {
            Language.CPP: self._params.cpp_time_factor,
            Language.PYTHON: self._params.python_time_factor,
        }
        limits = {
            language: Limits(stated * factor, candidate.memory_bytes)
            for language, factor in factors.items()
        }
        samples = list(self._given.read_tests(candidate.id))
        solutions = (*candidate.references, *generation.solutions)
        voters = self._voters(candidate, solutions, samples, limits)
        if isinstance(voters, str):
            return voters
        inputs, lost = self._inputs(candidate.id, generation)
        generated = self._agreed(candidate, inputs, voters, limits)
        if len(generated) < self._params.min_tests:
            return "; ".join(
                (
                    f"the solutions agree on {len(generated)} of {GENERATED_TESTS} generated "
                    f"inputs, fewer than {self._params.min_tests}",
                    *lost,
                )
            )
        return [*samples, *generated], voters

    def _voters(
        self,
        candidate: Candidate,
        solutions: Sequence[Program],
        samples: Sequence[Test],
        limits: Mapping[Language, Limits],
    ) -> list[Program] | str:
        """The solutions that pass every sample, or why too few do."""
        submissions = [
            Submission(id=str(number), problem_id=candidate.id, program=solution)
            for number, solution in enumerate(solutions)
        ]
        outcomes = self._judging.judge(
            submissions,
            {candidate.id: candidate},
            lambda submission: limits[submission.program.language],
            lambda _: samples,
        )
        passed: set[int] = set()
        failures: list[str] = []
        for submission, outcome in outcomes:
            solution = solutions[int(submission.id)]
            if outcome.passed:
                passed.add(int(submission.id))
            else:
                failures.append(f"{_author(solution)} {solution.language}: {outcome.detail}")
        if len(passed) < MIN_SOLUTIONS:
            return (
                f"fewer than {MIN_SOLUTIONS} solutions pass the samples: "
                f"{'; '.join(sorted(failures))}"
            )
        return [solutions[number] for number in sorted(passed)]

    def _inputs(self, problem_id: str, generation: Generation) -> tuple[dict[int, str], list[str]]:
        """The inputs the generator prints that the input validator accepts, by index, and how
        many runs of each failed, with the first failure."""
        kit = Limits(self._params.kit_seconds, VALIDATE_LIMITS.memory_bytes)
        generator = python(generation.generator)
        printed = self._judging.run(
            [
                Run(
                    key=str(index),
                    program=generator,
                    limits=kit,
                    input=None,
                    arguments=(str(index), str(_seed(problem_id))),
                    output_bytes=GENERATED_INPUT_BYTES,
                )
                for index in range(GENERATED_TESTS)
            ]
        )
        inputs = {
            int(key): ran.output.decode(errors="replace")
            for key, ran in printed.items()
            if ran.failure is None
        }
        validator = python(generation.input_validator)
        validated = self._judging.run(
            [
                Run(key=str(index), program=validator, limits=kit, input=text)
                for index, text in inputs.items()
            ]
        )
        accepted = {
            index: inputs[index]
            for index in sorted(inputs)
            if validated[str(index)].failure is None
        }
        return accepted, [
            *_failures("the generator", printed),
            *_failures("the input validator", validated),
        ]

    def _agreed(
        self,
        candidate: Candidate,
        inputs: Mapping[int, str],
        voters: Sequence[Program],
        limits: Mapping[Language, Limits],
    ) -> list[Test]:
        """The tests made of the ``inputs`` the voters agree on."""
        harnessed = [runnable(candidate.call, voter) for voter in voters]
        ran = self._judging.run(
            [
                Run(
                    key=_key(index, number),
                    program=voter,
                    limits=limits[voter.language],
                    input=text,
                    output_bytes=GENERATED_INPUT_BYTES,
                )
                for index, text in inputs.items()
                for number, voter in enumerate(harnessed)
            ]
        )
        tests: dict[int, Test] = {}
        checks: list[Check] = []
        for index, text in inputs.items():
            answers = [
                (_key(index, number), result.output)
                for number in range(len(voters))
                if (result := ran[_key(index, number)]).failure is None
            ]
            if len(answers) < MIN_SOLUTIONS:
                continue
            test = Test(
                name=f"generated-{index:02d}",
                input=text,
                answer=answers[0][1].decode(errors="replace"),
            )
            tests[index] = test
            checks.extend(Check(key, candidate.id, test, output) for key, output in answers)
        verdicts = self._judging.check(checks, {candidate.id: candidate.judge})
        for key, verdict in verdicts.items():
            if verdict is not None:
                tests.pop(int(key.split("#")[0]), None)
        return [tests[index] for index in sorted(tests)]


def _failures(program: str, ran: Mapping[str, Ran]) -> list[str]:
    """How many of ``program``'s runs failed, with the first failure, or nothing when none
    did."""
    failed = [result.failure for _, result in sorted(ran.items(), key=lambda item: int(item[0]))]
    reasons = [failure for failure in failed if failure is not None]
    if not reasons:
        return []
    return [
        f"{program} fails on {len(reasons)} of {len(failed)} inputs, the first with {reasons[0]}"
    ]


def _author(solution: Program) -> str:
    """Who wrote ``solution``: a teacher's model, or the source."""
    return solution.model if isinstance(solution, Solution) else "source"


def _key(index: int, voter: int) -> str:
    return f"{index}#{voter}"


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-agree"))
