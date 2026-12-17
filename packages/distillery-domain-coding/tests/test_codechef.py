from datetime import date

from distillery.domains.coding import codechef
from distillery.domains.coding.codechef import LICENSE, MEMORY_BYTES, CodeChefSource
from distillery.domains.coding.records import Collected, DefaultJudge, TestKind
from distillery.domains.coding.testing import (
    COLLECTED,
    CONTEST_DATE,
    NOTED_SAMPLE_MARKDOWN,
    RELEASED_AFTER,
    SAMPLE,
    CodeChefProblem,
    codechef_site,
    collect_from,
    outcomes,
)
from distillery.domains.coding.web import REQUEST_SECONDS

STATEMENT = f"""# Addition

Add **two** integers $A$ and $B$.

## Input

The only line holds $A$ and $B$.

## Output

Print $A+B$.

## Constraints

- $1 \\leq A, B \\leq 10^9$

{NOTED_SAMPLE_MARKDOWN}"""


def _collect(
    problems: list[CodeChefProblem],
    sleeps: list[float] | None = None,
    refusing: tuple[str, ...] = (),
) -> list[Collected]:
    return collect_from(
        CodeChefSource(),
        codechef_site(problems),
        [] if sleeps is None else sleeps,
        refusing=refusing,
    )


def test_collects_a_problem_of_a_division() -> None:
    sleeps: list[float] = []
    [read] = _collect([CodeChefProblem()], sleeps)
    assert isinstance(read, tuple)
    candidate, samples = read
    assert candidate.model_dump(exclude={"generation"}) == {
        "id": "codechef-start300-addtwo",
        "source": "codechef",
        "contest": "START300",
        "name": "Addition",
        "date": CONTEST_DATE,
        "difficulty": "medium",
        "statement": STATEMENT,
        "figure": False,
        "tests": TestKind.GENERATED,
        "judge": DefaultJudge().model_dump(),
        "memory_bytes": MEMORY_BYTES,
        "license": LICENSE,
        "credits": "Starters START300, problem ADDTWO: https://www.codechef.com/problems/ADDTWO",
        "source_time_seconds": 1.5,
        **COLLECTED,
    }
    assert samples == [SAMPLE]
    assert sleeps == [REQUEST_SECONDS] * 5


def test_reads_each_contest_after_the_release_oldest_first() -> None:
    problems = [
        CodeChefProblem(contest="START301", started=date(2026, 5, 2), division=None),
        CodeChefProblem(code="OLDER", contest="START299", started=date(2026, 4, 18)),
        CodeChefProblem(code="BEFORE", contest="START250", started=RELEASED_AFTER),
    ]
    assert outcomes(_collect(problems)) == [
        ("codechef-start299-older", "medium"),
        ("codechef-start301-addtwo", "medium"),
    ]


def test_reads_a_problem_two_divisions_share_once() -> None:
    problems = [CodeChefProblem(division="C"), CodeChefProblem(division="D")]
    assert outcomes(_collect(problems)) == [("codechef-start300-addtwo", "medium")]


def test_excludes_what_it_cannot_judge_or_has_seen() -> None:
    problems = [
        CodeChefProblem(code="REUSED", added=RELEASED_AFTER),
        CodeChefProblem(code="ASK", tags=("Interactive",)),
        CodeChefProblem(code="ASKS", output_format="This is an interactive problem."),
        CodeChefProblem(code="NEW", rating=-1),
        CodeChefProblem(code="BARE", components=False),
        CodeChefProblem(code="HIDDEN", served=False),
        CodeChefProblem(code="HARD", rating=2500, explained=False),
        CodeChefProblem(code="LOCKED"),
    ]
    locked = f"{codechef.API}/contests/START300D/problems/LOCKED"
    assert outcomes(_collect(problems, refusing=(locked,))) == [
        ("codechef-start300-reused", f"added on {RELEASED_AFTER}, not after {RELEASED_AFTER}"),
        ("codechef-start300-ask", "interactive problem"),
        ("codechef-start300-asks", "interactive problem"),
        ("codechef-start300-new", "no difficulty rating yet"),
        ("codechef-start300-bare", "the API gives no statement parts"),
        (
            "codechef-start300-hidden",
            "cannot fetch https://www.codechef.com/api/contests/START300D/problems/HIDDEN",
        ),
        ("codechef-start300-hard", "hard"),
        ("codechef-start300-locked", "not public: CodeChef refuses it to visitors"),
    ]


def test_reads_the_float_tolerance() -> None:
    output = "Your answer is accepted if its absolute error is at most $10^{-6}$."
    [read] = _collect([CodeChefProblem(output_format=output)])
    assert isinstance(read, tuple)
    assert read[0].judge == DefaultJudge(float_absolute_tolerance=1e-6)


def test_the_source_is_named_codechef() -> None:
    assert CodeChefSource().name == codechef.SOURCE
