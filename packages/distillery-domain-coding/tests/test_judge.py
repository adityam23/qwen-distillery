from collections.abc import Mapping, Sequence

import pytest

from distillery.core.testing import SubprocessPool
from distillery.domains.coding.judge import (
    Check,
    Judging,
    Limits,
    Outcome,
    Run,
    Submission,
    compare,
)
from distillery.domains.coding.records import (
    CheckerJudge,
    DefaultJudge,
    Judge,
    Language,
    Program,
    Test,
    ValidatorJudge,
    python,
)
from distillery.domains.coding.testing import (
    CHECKER,
    CPP_SOLUTION,
    GENERATOR,
    SAMPLE,
    SLOW_SOLUTION,
    SOLUTION,
    TESTS,
    VALIDATOR,
    WRONG_SOLUTION,
    sample_problem,
)

DEFAULT = DefaultJudge()
LIMITS = Limits(time_seconds=1.0, memory_bytes=256 * 2**20)
VALIDATED = ValidatorJudge(sources={"validate.cpp": VALIDATOR})
CHECKED = CheckerJudge(source=CHECKER)


@pytest.mark.parametrize(
    ("judge", "output", "answer", "verdict"),
    [
        (DefaultJudge(), "3\n", "3\n", None),
        (DefaultJudge(), "  YES \n\n", "yes", None),
        (
            DefaultJudge(case_sensitive=True),
            "YES",
            "yes",
            "wrong answer: token 1 is 'YES', expected 'yes'",
        ),
        (
            DefaultJudge(space_change_sensitive=True),
            "1  2",
            "1 2",
            "wrong answer: token 2 is '  ', expected ' '",
        ),
        (DefaultJudge(), "1 2 3", "1 2", "wrong answer: 3 tokens, expected 2"),
        (DefaultJudge(float_absolute_tolerance=0.01), "1.005", "1", None),
        (
            DefaultJudge(float_absolute_tolerance=0.01),
            "1.02",
            "1",
            "wrong answer: token 1 is '1.02', expected '1'",
        ),
        (DefaultJudge(float_relative_tolerance=0.01), "1005", "1000", None),
        (
            DefaultJudge(float_relative_tolerance=0.01),
            "x",
            "1000",
            "wrong answer: token 1 is 'x', expected '1000'",
        ),
        (DefaultJudge(float_relative_tolerance=0.01), "word", "word", None),
        (DefaultJudge(float_relative_tolerance=0.01), "inf", "inf", None),
    ],
)
def test_compares_like_the_default_validator(
    judge: DefaultJudge, output: str, answer: str, verdict: str | None
) -> None:
    assert compare(judge, output, answer) == verdict


def _judge(
    programs: Mapping[str, str | Program],
    judge: Judge = DEFAULT,
    tests: Sequence[Test] = TESTS,
    limits: Limits = LIMITS,
) -> dict[str, Outcome]:
    submissions = [
        Submission(id=name, problem_id="p", program=python(p) if isinstance(p, str) else p)
        for name, p in programs.items()
    ]
    outcomes = Judging(SubprocessPool()).judge(
        submissions, {"p": sample_problem("p", judge)}, lambda _: limits, lambda _: tests
    )
    return {submission.id: outcome for submission, outcome in outcomes}


def test_judges_programs_on_every_test() -> None:
    outcomes = _judge(
        {
            "right": SOLUTION,
            "wrong": WRONG_SOLUTION,
            "crash": "raise SystemExit(3)",
            "loud": "print('x' * 3_000_000)",
        }
    )
    assert outcomes["right"].passed
    assert outcomes["right"].detail == "passed"
    assert outcomes["right"].seconds > 0
    assert outcomes["wrong"].detail.startswith("test 1: wrong answer: token 1 is '-1'")
    assert outcomes["crash"].detail.startswith("test 1: runtime error (exit 3)")
    assert outcomes["loud"].detail == "test 1: output limit exceeded"


def test_compiles_and_judges_cpp_programs() -> None:
    def cpp(source: str) -> Program:
        return Program(language=Language.CPP, source=source)

    outcomes = _judge(
        {
            "right": cpp(CPP_SOLUTION),
            "same": cpp(CPP_SOLUTION),
            "wrong": cpp(CPP_SOLUTION.replace("a + b", "a - b")),
            "broken": cpp("int main( {"),
        }
    )
    assert outcomes["right"].passed
    assert outcomes["same"].passed
    assert outcomes["wrong"].detail.startswith("test 1: wrong answer")
    assert outcomes["broken"].detail.startswith("test 1: does not compile: ")


def test_runs_programs_with_arguments_and_without_input() -> None:
    limits = Limits(time_seconds=10.0, memory_bytes=256 * 2**20)
    ran = Judging(SubprocessPool()).run(
        [
            Run(
                key="gen",
                program=python(GENERATOR),
                limits=limits,
                input=None,
                arguments=("4", "9"),
            ),
            Run(key="sum", program=python(SOLUTION), limits=limits, input="2 2\n"),
            Run(key="crash", program=python("raise SystemExit(1)"), limits=limits, input=None),
        ]
    )
    assert ran["gen"].output == b"4 7\n"
    assert ran["gen"].failure is None
    assert ran["sum"].output == b"4\n"
    assert (ran["crash"].failure or "").startswith("runtime error (exit 1)")


def test_checks_outputs_by_each_problem_judge_in_order() -> None:
    verdicts = Judging(SubprocessPool()).check(
        [
            Check("default-right", "d", SAMPLE, b"3\n"),
            Check("default-wrong", "d", SAMPLE, b"4\n"),
            Check("validated-right", "v", SAMPLE, b"3"),
            Check("validated-wrong", "v", SAMPLE, b"5"),
            Check("checked-right", "c", SAMPLE, b"3\n"),
            Check("checked-wrong", "c", SAMPLE, b"5\n"),
        ],
        {"d": DEFAULT, "v": VALIDATED, "c": CHECKED},
    )
    assert list(verdicts.items()) == [
        ("default-right", None),
        ("default-wrong", "wrong answer: token 1 is '4', expected '3'"),
        ("validated-right", None),
        ("validated-wrong", "wrong answer: expected 3"),
        ("checked-right", None),
        ("checked-wrong", "wrong answer: the checker printed '0'"),
    ]


def test_a_slow_program_exceeds_the_time_limit() -> None:
    outcome = _judge({"slow": SLOW_SOLUTION})["slow"]
    assert not outcome.passed
    assert outcome.detail.startswith("test 1: time limit exceeded")


def test_a_program_stops_at_its_first_failing_test() -> None:
    tests = [*TESTS, Test(name="secret/2", input="1 1\n", answer="3\n")]
    outcome = _judge({"right": SOLUTION}, tests=tests)["right"]
    assert outcome.detail.startswith("test 3: wrong answer")


def test_judges_with_a_compiled_validator() -> None:
    outcomes = _judge({"right": SOLUTION, "wrong": WRONG_SOLUTION}, VALIDATED)
    assert outcomes["right"].passed
    assert outcomes["wrong"].detail == "test 1: wrong answer: expected 3"


def test_fails_every_program_when_the_validator_does_not_compile() -> None:
    broken = ValidatorJudge(sources={"validate.cpp": "int main( {"})
    outcome = _judge({"right": SOLUTION}, broken)["right"]
    assert outcome.detail.startswith("validator does not compile: ")
    judging = Judging(SubprocessPool())
    assert list(judging.compile_validators({"p": broken, "q": DefaultJudge()})) == ["p"]


def test_a_validator_that_crashes_fails_the_program() -> None:
    crashing = ValidatorJudge(sources={"validate.cpp": "int main() { return 1; }"})
    assert _judge({"right": SOLUTION}, crashing)["right"].detail == (
        "test 1: validator failed (exit 1)"
    )


def test_judges_with_a_python_checker() -> None:
    outcomes = _judge({"right": SOLUTION, "wrong": WRONG_SOLUTION}, CHECKED)
    assert outcomes["right"].passed
    assert outcomes["wrong"].detail == "test 1: wrong answer: the checker printed '0'"


def test_a_checker_that_crashes_fails_the_program() -> None:
    crashing = CheckerJudge(source="raise SystemExit('no')")
    assert _judge({"right": SOLUTION}, crashing)["right"].detail == (
        "test 1: checker failed (exit 1): no"
    )


def test_judges_problems_a_few_at_a_time() -> None:
    held: list[str] = []
    submissions = [
        Submission(id=f"{problem}-{n}", problem_id=problem, program=python(SOLUTION))
        for problem in ("a", "b", "c")
        for n in range(4)
    ]

    def tests(problem: str) -> Sequence[Test]:
        held.append(problem)
        return TESTS

    outcomes = Judging(SubprocessPool(concurrency=2)).judge(
        submissions, {p: sample_problem(p) for p in "abc"}, lambda _: LIMITS, tests
    )
    assert all(outcome.passed for _, outcome in outcomes)
    assert held == ["a", "b", "c"]
