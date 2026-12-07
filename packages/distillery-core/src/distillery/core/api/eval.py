"""The EvalSuite interface for scoring a model's answers (ADR-0005, ADR-0017, ADR-0042).

Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.eval``.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from enum import StrEnum
from statistics import fmean
from typing import Final, Protocol

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.sandbox import SandboxPool

PASS_AT_1: Final = "pass_at_1"
"""The metric name of the mean pass@1. MLflow does not allow ``@`` in metric names."""


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class ChatMessage(ApiModel):
    role: Role
    content: str


class EvalProblem(ApiModel):
    """One problem of a suite: the conversation the model answers, and the labels its scores
    are reported by, such as ``{"source": "codeforces", "difficulty": "1600"}``."""

    id: str = Field(min_length=1)
    messages: tuple[ChatMessage, ...] = Field(min_length=1)
    labels: dict[str, str] = Field(default_factory=dict[str, str])


class EvalAnswer(ApiModel):
    """The model's ``sample``-th answer to a problem."""

    problem_id: str
    sample: int = Field(ge=0)
    text: str


class EvalVerdict(ApiModel):
    """Whether an answer solved its problem, and why not when it did not."""

    problem_id: str
    sample: int = Field(ge=0)
    passed: bool
    detail: str = ""


class EvalSuite(Protocol):
    """A fixed set of problems and how to score answers to them."""

    def problems(self) -> Sequence[EvalProblem]:
        """The suite's problems, each id once, in a stable order."""
        ...

    def score(self, answers: Sequence[EvalAnswer], sandbox: SandboxPool) -> Iterator[EvalVerdict]:
        """Score ``answers``, running whatever they need in ``sandbox``, and yield one verdict
        per answer in any order. Raises ``KeyError`` for an answer to no problem of the
        suite."""
        ...


def pass_at_1(problems: Sequence[EvalProblem], verdicts: Iterable[EvalVerdict]) -> dict[str, float]:
    """The mean pass@1 over ``problems``, overall as ``pass_at_1`` and for each label value as
    ``pass_at_1/<label>/<value>``.

    A problem's pass@1 is the share of its verdicts that passed; a problem without verdicts
    scores 0. Raises ``KeyError`` for a verdict on a problem not in ``problems``."""
    passes: dict[str, list[bool]] = {problem.id: [] for problem in problems}
    for verdict in verdicts:
        passes[verdict.problem_id].append(verdict.passed)
    scores = {problem: fmean(passed) if passed else 0.0 for problem, passed in passes.items()}
    groups: defaultdict[str, list[float]] = defaultdict(list)
    for problem in problems:
        groups[PASS_AT_1].append(scores[problem.id])
        for label, value in problem.labels.items():
            groups[f"{PASS_AT_1}/{label}/{value}"].append(scores[problem.id])
    return {name: fmean(values) for name, values in groups.items()}
