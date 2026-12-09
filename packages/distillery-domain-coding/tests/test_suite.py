from pathlib import Path

import pytest

from distillery.core.api import EvalAnswer, EvalProblem, EvalSuite, SandboxPool
from distillery.core.testing import SubprocessPool
from distillery.core.testing.contracts import EvalSuiteContract, Solver
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Test
from distillery.domains.coding.suite import CodingSuite, program, prompt
from distillery.domains.coding.testing import (
    FIXED,
    LEETCODE_SOLUTION,
    SOLUTION,
    WRONG_SOLUTION,
    leetcode_call,
    sample_problem,
    sample_set,
)


def _fenced(code: str, language: str = "python") -> str:
    return f"```{language}\n{code}\n```"


def _answer(_: EvalProblem) -> str:
    return f"The sum:\n\n{_fenced(SOLUTION)}\n"


class TestCodingSuite(EvalSuiteContract):
    @pytest.fixture
    def suite(self, tmp_path: Path) -> EvalSuite:
        return CodingSuite(sample_set(tmp_path), FIXED)

    @pytest.fixture
    def sandbox(self) -> SandboxPool:
        return SubprocessPool()

    @pytest.fixture
    def solve(self) -> Solver:
        return _answer


def test_holds_the_problems_asked_for_in_order(tmp_path: Path) -> None:
    suite = CodingSuite(sample_set(tmp_path), ["icpc-fpc2026-spare", FIXED[0]])
    problems = suite.problems()
    assert [problem.id for problem in problems] == ["icpc-fpc2026-spare", FIXED[0]]
    assert problems[0].labels == {
        "source": "icpc",
        "difficulty": "hard",
        "tests": "official",
        "figure": "yes",
    }


def test_refuses_problems_the_set_does_not_hold(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no problems \\['nowhere'\\]"):
        CodingSuite(sample_set(tmp_path), [FIXED[0], "nowhere"])


def test_reports_why_an_answer_fails(tmp_path: Path) -> None:
    suite = CodingSuite(sample_set(tmp_path), FIXED)
    answers = [
        EvalAnswer(problem_id=FIXED[1], sample=sample, text=_fenced(text))
        for sample, text in enumerate([SOLUTION, WRONG_SOLUTION])
    ]
    verdicts = {verdict.sample: verdict for verdict in suite.score(answers, SubprocessPool())}
    assert verdicts[0].passed
    assert verdicts[1].detail == "test 1: wrong answer: expected 3"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (f"{_fenced('a')}\ntext\n{_fenced('b', 'py')}\n{_fenced('c', 'cpp')}\n", "b\n"),
        (_fenced("x", "Python3 title"), "x\n"),
        (_fenced("x", ""), "x\n"),
        (_fenced("x = '```'"), "x = '```'\n"),
        ("print(1)", "print(1)"),
        (_fenced("x", "cpp"), _fenced("x", "cpp")),
    ],
)
def test_takes_the_last_python_block_of_an_answer(text: str, code: str) -> None:
    assert program(text) == code


def test_judges_a_function_call_problem_s_answers_through_the_harness(tmp_path: Path) -> None:
    files = SetFiles(tmp_path)
    problem = sample_problem("leetcode-weekly-contest-500-q1", call=leetcode_call())
    files.write_problems([problem])
    files.write_tests(problem.id, [Test(name="secret/1", input="1\n2\n", answer="3\n")])
    suite = CodingSuite(files, [problem.id])
    wrong = LEETCODE_SOLUTION.replace("a + b", "a - b")
    answers = [
        EvalAnswer(problem_id=problem.id, sample=sample, text=_fenced(text))
        for sample, text in enumerate([LEETCODE_SOLUTION, wrong])
    ]
    verdicts = {verdict.sample: verdict for verdict in suite.score(answers, SubprocessPool())}
    assert verdicts[0].passed
    assert verdicts[1].detail == "test 1: wrong answer: token 1 is '-1', expected '3'"
    text = prompt(problem)
    assert "The solution is a class that LeetCode's judge calls on each test" in text
    assert "def sum(self, a: int, b: int) -> int:\n```\n\nAnswer with" in text


def test_prompts_with_the_limits_and_the_statement() -> None:
    text = prompt(sample_problem(time_seconds=2.5))
    assert "within 2.5 seconds and 256 MiB of memory" in text
    assert "# Addition\n\nAdd two integers.\n" in text
    assert text.endswith("```python code block.")
