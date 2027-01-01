"""The coding eval suite: problems of a set, and Python answers judged on their tests
(ADR-0042, ADR-0049, ADR-0057)."""

from collections.abc import Iterator, Sequence

from distillery.core.api import (
    ChatMessage,
    EvalAnswer,
    EvalProblem,
    EvalVerdict,
    Role,
    SandboxPool,
)
from distillery.domains.coding.generation import ALIASES, code_blocks, how_called, starter
from distillery.domains.coding.judge import Judging, Limits, Submission
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Language, Problem, python


class CodingSuite:
    """The problems ``ids`` of the set in ``files``, in that order."""

    def __init__(self, files: SetFiles, ids: Sequence[str]) -> None:
        wanted = set(ids)
        found = {p.id: p for p in files.read_problems(Problem) if p.id in wanted}
        missing = wanted - found.keys()
        if missing:
            raise ValueError(f"the set has no problems {sorted(missing)}")
        self._files = files
        self._problems = {problem: found[problem] for problem in ids}
        self._eval_problems = tuple(_eval_problem(found[problem]) for problem in ids)

    def problems(self) -> Sequence[EvalProblem]:
        return self._eval_problems

    def score(self, answers: Sequence[EvalAnswer], sandbox: SandboxPool) -> Iterator[EvalVerdict]:
        for answer in answers:
            if answer.problem_id not in self._problems:
                raise KeyError(answer.problem_id)
        submissions = {f"{answer.problem_id}#{answer.sample}": answer for answer in answers}
        outcomes = Judging(sandbox).judge(
            [
                Submission(
                    id=key,
                    problem_id=answer.problem_id,
                    program=python(program(answer.text)),
                )
                for key, answer in submissions.items()
            ],
            self._problems,
            lambda submission: limits(self._problems[submission.problem_id]),
            lambda problem: list(self._files.read_tests(problem)),
        )
        for submission, outcome in outcomes:
            answer = submissions[submission.id]
            yield EvalVerdict(
                problem_id=answer.problem_id,
                sample=answer.sample,
                passed=outcome.passed,
                detail=outcome.detail,
            )


def program(text: str) -> str:
    """The program in an answer: its last fenced code block marked Python or not marked, or
    else the whole answer."""
    python = ALIASES[Language.PYTHON]
    blocks = [code for info, code in code_blocks(text) if not info or info in python]
    return blocks[-1] if blocks else text


def prompt(problem: Problem) -> str:
    return (
        "Solve the following programming problem in Python 3. "
        f"{how_called(problem.call, Language.PYTHON)} It must finish each test within "
        f"{problem.time_seconds:g} seconds and {problem.memory_bytes // 2**20} MiB of memory."
        f"\n\n{problem.statement.rstrip()}{starter(problem.call, Language.PYTHON)}\n\n"
        "Answer with the complete program in one ```python code block."
    )


def _eval_problem(problem: Problem) -> EvalProblem:
    return EvalProblem(
        id=problem.id,
        messages=(ChatMessage(role=Role.USER, content=prompt(problem)),),
        labels={
            "source": problem.source,
            "difficulty": problem.difficulty,
            "tests": problem.tests,
            "figure": "yes" if problem.figure else "no",
        },
    )


def limits(problem: Problem) -> Limits:
    """What an answer to ``problem`` may take per test."""
    return Limits(time_seconds=problem.time_seconds, memory_bytes=problem.memory_bytes)
