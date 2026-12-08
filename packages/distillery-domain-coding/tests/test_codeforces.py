import json
from datetime import date
from pathlib import Path

import pytest

from distillery.domains.coding import codeforces
from distillery.domains.coding.codeforces import (
    LICENSE,
    REQUEST_SECONDS,
    SITE,
    CodeforcesSource,
    difficulty,
    read_page,
)
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import (
    Candidate,
    Collected,
    DefaultJudge,
    Exclusion,
    TestKind,
)
from distillery.domains.coding.sources import collect
from distillery.domains.coding.testing import (
    CODEFORCES_ROBOTS,
    CONTEST_DATE,
    RELEASED_AFTER,
    SAMPLE,
    CodeforcesProblem,
    codeforces_page,
    codeforces_site,
    web_client,
)

STATEMENT = """# Addition

Add **two** integers $a$ and $b$.

*Figure not shown.*

## Input

One line with $a$ and $b$: $$1 \\le a, b \\le 10^9$$

## Output

Print $a+b$.

## Note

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


def test_reads_a_page_without_what_it_hides() -> None:
    page = read_page(codeforces_page(figure=True), "Addition")
    assert page.statement.markdown == STATEMENT
    assert page.statement.figure
    assert "envy" not in page.statement.markdown
    assert page.samples == [SAMPLE]
    assert page.time_seconds == 2.0
    assert page.memory_bytes == 256 * 2**20
    assert page.judge == DefaultJudge()


def test_reads_samples_from_plain_blocks() -> None:
    page = read_page(codeforces_page(lines_in_divs=False), "Addition")
    assert page.samples == [SAMPLE]
    assert not page.statement.figure


@pytest.mark.parametrize(
    ("output", "judge"),
    [
        (
            "Your answer is accepted if its absolute or relative error is at most $$$10^{-6}$$$.",
            DefaultJudge(float_absolute_tolerance=1e-6, float_relative_tolerance=1e-6),
        ),
        (
            "The absolute error must not exceed $$$10^{-4}$$$.",
            DefaultJudge(float_absolute_tolerance=1e-4),
        ),
        (
            "Relative error up to $$$10^{-9}$$$ is fine.",
            DefaultJudge(float_relative_tolerance=1e-9),
        ),
    ],
    ids=["both", "absolute", "relative"],
)
def test_reads_the_float_tolerance(output: str, judge: DefaultJudge) -> None:
    assert read_page(codeforces_page(output=output), "Addition").judge == judge


@pytest.mark.parametrize(
    ("page", "match"),
    [
        (codeforces_page(output="Absolute error up to 0.001 is fine."), "not a power of ten"),
        (codeforces_page(input_file="input.txt"), "standard input"),
        ("<html><body><p>Not found</p></body></html>", "no problem statement"),
    ],
    ids=["tolerance", "file", "missing"],
)
def test_refuses_a_page_it_cannot_judge_by(page: str, match: str) -> None:
    with pytest.raises(FormatError, match=match):
        read_page(page, "Addition")


@pytest.mark.parametrize(
    ("rating", "name"),
    [
        (800, "easy"),
        (1200, "easy"),
        (1300, "medium"),
        (1800, "medium"),
        (2400, "medium-hard"),
        (2500, "hard"),
    ],
)
def test_difficulty_follows_the_rating(rating: int, name: str) -> None:
    assert difficulty(rating) == name


def _collect(
    site: dict[str, bytes], sleeps: list[float], robots: str = CODEFORCES_ROBOTS
) -> list[Collected]:
    client = web_client(site, robots)
    return list(collect(CodeforcesSource(), Path(), client, RELEASED_AFTER, sleeps.append))


def test_collects_problems_of_contests_finished_after_the_release() -> None:
    sleeps: list[float] = []
    problems = [
        CodeforcesProblem(rating=1500),
        CodeforcesProblem(index="B", tags=("interactive", "math")),
        CodeforcesProblem(index="C", tags=("*special",)),
        CodeforcesProblem(index="D", rating=None),
        CodeforcesProblem(index="E", page=None),
        CodeforcesProblem(contest_id=2291, finished=False),
        CodeforcesProblem(contest_id=2100, started=date(2026, 1, 10)),
    ]
    url = f"{SITE}/problemset/problem/2290/A"
    page = read_page(codeforces_page(), "Addition")
    expected = Candidate(
        id="codeforces-2290-a",
        source="codeforces",
        contest="2290",
        name="Addition",
        date=CONTEST_DATE,
        difficulty="medium",
        statement=page.statement.markdown,
        figure=False,
        tests=TestKind.GENERATED,
        judge=DefaultJudge(),
        memory_bytes=256 * 2**20,
        license=LICENSE,
        credits=f"Codeforces Round 2290, problem A: {url}",
        source_time_seconds=2.0,
        time_multiplier=1.0,
        references=(),
    )
    read, *excluded = _collect(codeforces_site(problems), sleeps)
    assert read == (expected, [SAMPLE])
    assert [
        (exclusion.id, exclusion.reason.split(":")[0])
        for exclusion in excluded
        if isinstance(exclusion, Exclusion)
    ] == [
        ("codeforces-2290-b", "interactive problem"),
        ("codeforces-2290-c", "special problem"),
        ("codeforces-2290-d", "no rating yet, so no difficulty"),
        ("codeforces-2290-e", "cannot fetch https"),
    ]
    assert sleeps == [REQUEST_SECONDS] * 4


def test_a_failed_api_call_excludes_the_source() -> None:
    site = codeforces_site([CodeforcesProblem()])
    site[f"{SITE}/api/contest.list?gym=false"] = json.dumps(
        {"status": "FAILED", "comment": "Call limit exceeded"}
    ).encode()
    reason = "source not fetched: contest.list failed: Call limit exceeded"
    assert _collect(site, []) == [Exclusion(id="codeforces", reason=reason)]


def test_a_reply_that_is_not_the_api_excludes_the_source() -> None:
    site = codeforces_site([CodeforcesProblem()])
    site[f"{SITE}/api/problemset.problems"] = b"<html>busy</html>"
    [exclusion] = _collect(site, [])
    assert isinstance(exclusion, Exclusion)
    assert exclusion.reason.startswith("source not fetched: problemset.problems replied")


def test_only_fetches_what_robots_txt_allows() -> None:
    [exclusion] = _collect(codeforces_site([]), [], robots="User-agent: *\nDisallow: /api/\n")
    assert isinstance(exclusion, Exclusion)
    assert "does not allow fetching" in exclusion.reason


def test_the_source_is_named_codeforces() -> None:
    assert CodeforcesSource().name == codeforces.SOURCE
