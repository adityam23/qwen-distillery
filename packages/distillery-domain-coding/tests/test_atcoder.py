from datetime import date

import pytest

from distillery.domains.coding import atcoder
from distillery.domains.coding.atcoder import (
    LICENSE,
    RATING_DIFFICULTIES,
    SCORE_DIFFICULTIES,
    AtCoderSource,
    read_page,
)
from distillery.domains.coding.contest_sites import RefusedError, difficulty
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Collected, DefaultJudge, TestKind
from distillery.domains.coding.testing import (
    CONTEST_DATE,
    NOTED_SAMPLE_MARKDOWN,
    SAMPLE,
    AtCoderProblem,
    atcoder_page,
    atcoder_site,
    collect_from,
    outcomes,
)
from distillery.domains.coding.web import REQUEST_SECONDS

STATEMENT = f"""# Addition

## Problem Statement

Add **two** integers $A$ and $B$.

## Constraints

- $1 \\leq A, B \\leq 10^9$

## Input

The input is given in the following format:

    A B

## Output

Print $A+B$.

{NOTED_SAMPLE_MARKDOWN}"""


def test_reads_the_english_statement() -> None:
    page = read_page(atcoder_page(), "Addition")
    assert page.statement.markdown == STATEMENT
    assert page.samples == [SAMPLE]
    assert page.time_seconds == 2.0
    assert page.memory_bytes == 1024 * 2**20
    assert page.judge == DefaultJudge()
    assert page.score == 300


def test_reads_a_page_without_a_score() -> None:
    page = read_page(atcoder_page(score=None), "Addition")
    assert page.score is None
    assert page.statement.markdown == STATEMENT


def test_reads_the_float_tolerance() -> None:
    output = "Your answer is judged correct if its absolute or relative error is at most "
    page = read_page(atcoder_page(output=f"{output}<var>10^{{-6}}</var>."), "Addition")
    assert page.judge == DefaultJudge(float_absolute_tolerance=1e-6, float_relative_tolerance=1e-6)


@pytest.mark.parametrize(
    ("page", "match"),
    [
        (atcoder_page(english=False), "no English statement"),
        (atcoder_page(statement="This is an interactive task."), "interactive problem"),
        ("<html><body></body></html>", "no time and memory limits"),
        (atcoder_page().replace("</span></span>", ""), "does not end"),
    ],
    ids=["japanese", "interactive", "limits", "unclosed"],
)
def test_refuses_a_page_it_cannot_judge_by(page: str, match: str) -> None:
    with pytest.raises((FormatError, RefusedError), match=match):
        read_page(page, "Addition")


@pytest.mark.parametrize(
    ("value", "bands", "name"),
    [
        (400, RATING_DIFFICULTIES, "easy"),
        (1200, RATING_DIFFICULTIES, "medium"),
        (2000, RATING_DIFFICULTIES, "medium-hard"),
        (2000.4, RATING_DIFFICULTIES, "hard"),
        (200, SCORE_DIFFICULTIES, "easy"),
        (300, SCORE_DIFFICULTIES, "medium"),
        (400, SCORE_DIFFICULTIES, "medium-hard"),
        (500, SCORE_DIFFICULTIES, "hard"),
    ],
)
def test_difficulty_follows_the_estimate_or_the_score(
    value: float, bands: tuple[tuple[int, str], ...], name: str
) -> None:
    assert difficulty(value, bands) == name


def _collect(problems: list[AtCoderProblem], sleeps: list[float]) -> list[Collected]:
    return collect_from(AtCoderSource(), atcoder_site(problems), sleeps)


def test_collects_problems_first_published_after_the_release() -> None:
    sleeps: list[float] = []
    problems = [
        AtCoderProblem(estimate=1999.6),
        AtCoderProblem(index="D", task="abc450_d", estimate=None),
        AtCoderProblem(index="E", task="abc450_e", estimate=None, page=atcoder_page(score=None)),
        AtCoderProblem(index="G", task="abc450_g", page=None),
        AtCoderProblem(contest="ahc060", index="A", task="ahc060_a", title="AHC 060"),
        AtCoderProblem(contest="abc440", index="A", task="abc440_a", started=date(2026, 1, 10)),
    ]
    url = "https://atcoder.jp/contests/abc450/tasks/abc450_c"
    read, *others = _collect(problems, sleeps)
    assert isinstance(read, tuple)
    candidate, samples = read
    assert candidate.model_dump(exclude={"judge", "generation"}) == {
        "id": "atcoder-abc450-c",
        "source": "atcoder",
        "contest": "abc450",
        "name": "Addition",
        "date": CONTEST_DATE,
        "difficulty": "medium-hard",
        "statement": STATEMENT,
        "figure": False,
        "tests": TestKind.GENERATED,
        "memory_bytes": 1024 * 2**20,
        "license": LICENSE,
        "credits": f"AtCoder Beginner Contest 450, problem C: {url}",
        "source_time_seconds": 2.0,
        "time_multiplier": 1.0,
        "references": (),
        "call": None,
    }
    assert samples == [SAMPLE]
    assert outcomes(others) == [
        ("atcoder-abc450-d", "medium"),
        ("atcoder-abc450-e", "no estimated difficulty and no score"),
        ("atcoder-abc450-g", f"cannot fetch {url[:-1]}g"),
        ("atcoder-ahc060-a", "heuristic contest, scored rather than judged"),
    ]
    assert sleeps == [REQUEST_SECONDS] * 8


def test_a_reused_problem_keeps_its_first_contest() -> None:
    first = AtCoderProblem(contest="abc449", task="abc450_c", started=date(2026, 4, 18))
    [read] = _collect([AtCoderProblem(), first], [])
    assert isinstance(read, tuple)
    assert (read[0].id, read[0].date) == ("atcoder-abc449-c", date(2026, 4, 18))


def test_a_problem_first_published_before_the_release_is_not_read() -> None:
    old = AtCoderProblem(contest="abc440", started=date(2026, 1, 10))
    assert _collect([AtCoderProblem(), old], []) == []


def test_the_source_is_named_atcoder() -> None:
    assert AtCoderSource().name == atcoder.SOURCE
