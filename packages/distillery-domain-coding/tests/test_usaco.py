from datetime import date
from pathlib import Path

import pytest

from distillery.domains.coding.records import Collected, DefaultJudge, Test, TestKind
from distillery.domains.coding.testing import (
    COLLECTED,
    CONTEST_DATE,
    RELEASED_AFTER,
    TESTS,
    USACO_CONTEST,
    UsacoProblem,
    collect_from,
    outcomes,
    usaco_site,
)
from distillery.domains.coding.usaco import (
    LICENSE,
    MEMORY_BYTES,
    TIME_SECONDS,
    UsacoContest,
    UsacoSource,
)

STATEMENT = """# Addition

Add two integers $A$ and $B$.

## Input format

The only line holds $A$ and $B$.

## Output format

Print $A+B$.

## Scoring

- Input 2: no additional constraints.

## Note

**Sample 1:**

$1+2=3$.

## Sample 1

Input:

```
1 2
```

Output:

```
3
```
"""


def _source(started: date = CONTEST_DATE) -> UsacoSource:
    return UsacoSource(contests=(UsacoContest(page=USACO_CONTEST, date=started),))


def _collect(tmp_path: Path, problems: list[UsacoProblem]) -> list[Collected]:
    return collect_from(_source(), usaco_site(problems), [], directory=tmp_path)


def test_collects_a_problem_with_its_official_tests(tmp_path: Path) -> None:
    [read] = _collect(tmp_path, [UsacoProblem()])
    assert isinstance(read, tuple)
    candidate, tests = read
    assert candidate.model_dump(exclude={"generation"}) == {
        "id": "usaco-1602",
        "source": "usaco",
        "contest": USACO_CONTEST,
        "name": "Addition",
        "date": CONTEST_DATE,
        "difficulty": "easy",
        "statement": STATEMENT,
        "figure": False,
        "tests": TestKind.OFFICIAL,
        "judge": DefaultJudge().model_dump(),
        "memory_bytes": MEMORY_BYTES,
        "license": LICENSE,
        "credits": (
            "USACO 2026 Contest, Bronze, problem 1: "
            "https://usaco.org/index.php?page=viewproblem2&cpid=1602"
        ),
        "source_time_seconds": TIME_SECONDS,
        **COLLECTED,
    }
    sample, secret = TESTS
    assert tests == [
        sample,
        Test(name="secret/1", input=sample.input, answer=sample.answer),
        Test(name="secret/2", input=secret.input, answer=secret.answer),
    ]


def test_difficulty_follows_the_division(tmp_path: Path) -> None:
    divisions = ("Bronze", "Silver", "Gold", "Platinum", "")
    problems = [
        UsacoProblem(cpid=1600 + number, division=division)
        for number, division in enumerate(divisions)
    ]
    assert [level for _, level in outcomes(_collect(tmp_path, problems))] == [
        "easy",
        "medium",
        "medium-hard",
        "hard",
        "hard",
    ]


@pytest.mark.parametrize(
    ("note", "seconds", "memory"),
    [
        ("The time limit for this problem is 4s.", 4.0, MEMORY_BYTES),
        ("The memory limit for this problem is 512MB, twice the default.", TIME_SECONDS, 2**29),
    ],
)
def test_reads_the_limits_a_note_states(
    tmp_path: Path, note: str, seconds: float, memory: int
) -> None:
    [read] = _collect(tmp_path, [UsacoProblem(note=note)])
    assert isinstance(read, tuple)
    assert (read[0].source_time_seconds, read[0].memory_bytes) == (seconds, memory)
    assert "Note:" not in read[0].statement


def test_excludes_interactive_problems(tmp_path: Path) -> None:
    problems = [UsacoProblem(prose="This is an interactive problem.")]
    assert outcomes(_collect(tmp_path, problems)) == [("usaco-1602", "interactive problem")]


def test_a_problem_that_accepts_any_answer_needs_a_checker(tmp_path: Path) -> None:
    [read] = _collect(tmp_path, [UsacoProblem(prose="If there are multiple solutions, print any.")])
    assert isinstance(read, tuple)
    assert read[0].needs_checker


def test_excludes_a_contest_before_the_release_without_fetching_it() -> None:
    collected = collect_from(_source(RELEASED_AFTER), {}, [])
    assert outcomes(collected) == [
        (
            f"usaco-{USACO_CONTEST}",
            f"contest started on {RELEASED_AFTER}, not after {RELEASED_AFTER}",
        )
    ]


def test_a_results_page_without_problems_excludes_the_source(tmp_path: Path) -> None:
    site = usaco_site([])
    assert outcomes(collect_from(_source(), site, [], directory=tmp_path)) == [
        ("usaco", "source not fetched: the results page lists no problems")
    ]


def test_the_source_is_named_usaco() -> None:
    assert _source().name == "usaco"
