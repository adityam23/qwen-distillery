import pytest

from distillery.core.api import (
    ChatMessage,
    DomainPack,
    EvalProblem,
    EvalSuite,
    EvalVerdict,
    Role,
    SandboxPool,
    pass_at_1,
)
from distillery.core.testing import SubprocessPool, WordDomain, WordSuite
from distillery.core.testing.contracts import DomainPackContract, EvalSuiteContract, Solver


class TestWordSuite(EvalSuiteContract):
    @pytest.fixture
    def suite(self) -> EvalSuite:
        return WordSuite()

    @pytest.fixture
    def sandbox(self) -> SandboxPool:
        return SubprocessPool()

    @pytest.fixture
    def solve(self) -> Solver:
        return WordSuite.solve


class TestWordDomain(DomainPackContract):
    @pytest.fixture
    def pack(self) -> DomainPack:
        return WordDomain()


def _problem(problem_id: str, **labels: str) -> EvalProblem:
    message = ChatMessage(role=Role.USER, content=problem_id)
    return EvalProblem(id=problem_id, messages=(message,), labels=labels)


def _verdict(problem_id: str, sample: int, passed: bool) -> EvalVerdict:
    return EvalVerdict(problem_id=problem_id, sample=sample, passed=passed)


def test_pass_at_1_averages_samples_then_problems_overall_and_by_label() -> None:
    problems = [_problem("a", source="cf"), _problem("b", source="cf"), _problem("c", source="lc")]
    verdicts = [
        _verdict("a", 0, True),
        _verdict("a", 1, False),
        _verdict("b", 0, True),
        _verdict("c", 0, False),
    ]
    assert pass_at_1(problems, verdicts) == {
        "pass_at_1": pytest.approx(0.5),
        "pass_at_1/source/cf": pytest.approx(0.75),
        "pass_at_1/source/lc": 0.0,
    }


def test_a_problem_without_verdicts_scores_zero() -> None:
    assert pass_at_1([_problem("a"), _problem("b")], [_verdict("a", 0, True)]) == {"pass_at_1": 0.5}


def test_a_verdict_on_an_unknown_problem_raises() -> None:
    with pytest.raises(KeyError):
        pass_at_1([_problem("a")], [_verdict("b", 0, True)])
