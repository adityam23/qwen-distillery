"""Conformance suite for ``EvalSuite`` (ADR-0042).

Subclass ``EvalSuiteContract`` and provide:

- ``suite``: the suite under test;
- ``sandbox``: a pool that can run what the suite's answers need;
- ``solve``: a correct answer to a problem of the suite.

An empty answer must fail every problem.
"""

from collections.abc import Callable

import pytest

from distillery.core.api.eval import EvalAnswer, EvalProblem, EvalSuite
from distillery.core.api.sandbox import SandboxPool

type Solver = Callable[[EvalProblem], str]


class EvalSuiteContract:
    """Behaviour every EvalSuite must show."""

    def test_problems_are_stable_and_named_once(self, suite: EvalSuite) -> None:
        problems = suite.problems()
        assert problems
        assert len({problem.id for problem in problems}) == len(problems)
        assert suite.problems() == problems

    def test_each_answer_gets_one_verdict_and_only_correct_ones_pass(
        self, suite: EvalSuite, sandbox: SandboxPool, solve: Solver
    ) -> None:
        problems = suite.problems()
        solved = [EvalAnswer(problem_id=p.id, sample=0, text=solve(p)) for p in problems]
        empty = [EvalAnswer(problem_id=p.id, sample=1, text="") for p in problems]
        verdicts = {
            (verdict.problem_id, verdict.sample): verdict.passed
            for verdict in suite.score([*solved, *empty], sandbox)
        }
        assert verdicts == {
            **{(answer.problem_id, 0): True for answer in solved},
            **{(answer.problem_id, 1): False for answer in empty},
        }

    def test_an_answer_to_no_problem_of_the_suite_raises(
        self, suite: EvalSuite, sandbox: SandboxPool
    ) -> None:
        answer = EvalAnswer(problem_id="no-such-problem", sample=0, text="")
        with pytest.raises(KeyError):
            list(suite.score([answer], sandbox))
