from datetime import date
from pathlib import Path

from distillery.domains.coding.coci import LICENSE, CociSource
from distillery.domains.coding.records import Collected, DefaultJudge, TestKind, python
from distillery.domains.coding.testing import (
    COLLECTED,
    CONTEST_DATE,
    RELEASED_AFTER,
    SOLUTION,
    TESTS,
    CociContest,
    CociTask,
    coci_site,
    collect_from,
    outcomes,
)

STATEMENT = """# Addition

Add two integers A and B. Each is at most $10^{9}$

## Input

The only line holds A and B.

## Output

Print A+B.

## Note

Clarification of the first example: 1+2=3.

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

FIRST = "coci-2026_2027-contest1"


def _collect(
    tmp_path: Path, contests: list[CociContest], site: dict[str, bytes] | None = None
) -> list[Collected]:
    pages = coci_site(contests) if site is None else site
    return collect_from(CociSource(), pages, [], directory=tmp_path)


def test_collects_a_task_with_its_official_tests(tmp_path: Path) -> None:
    [read] = _collect(tmp_path, [CociContest()])
    assert isinstance(read, tuple)
    candidate, tests = read
    assert candidate.model_dump(exclude={"generation"}) == {
        "id": f"{FIRST}-addition",
        "source": "coci",
        "contest": "2026_2027-contest1",
        "name": "Addition",
        "date": CONTEST_DATE,
        "difficulty": "easy",
        "statement": STATEMENT,
        "figure": False,
        "tests": TestKind.OFFICIAL,
        "judge": DefaultJudge().model_dump(),
        "memory_bytes": 512 * 2**20,
        "license": LICENSE,
        "credits": "COCI 2026/2027, contest 1, task Addition: https://hsin.hr/coci/contest1_tasks.pdf",
        "source_time_seconds": 1.0,
        **COLLECTED,
        "references": (python(SOLUTION).model_dump(),),
    }
    sample, secret = TESTS
    assert tests == [sample, secret.model_copy(update={"name": "secret/1a"})]


def test_difficulty_follows_the_task_position(tmp_path: Path) -> None:
    names = ("One", "Two", "Three", "Four", "Five")
    contest = CociContest(tasks=tuple(CociTask(name=name) for name in names))
    assert [level for _, level in outcomes(_collect(tmp_path, [contest]))] == [
        "easy",
        "medium",
        "medium-hard",
        "hard",
        "hard",
    ]


def test_reads_earlier_seasons_until_one_held_a_contest_before_the_release(
    tmp_path: Path,
) -> None:
    contests = [
        CociContest(number=1, held=date(2026, 10, 24)),
        CociContest(number=6, held=date(2026, 3, 14), archived=True),
        CociContest(number=5, held=RELEASED_AFTER, archived=True),
    ]
    assert [problem_id for problem_id, _ in outcomes(_collect(tmp_path, contests))] == [
        "coci-2025_2026-contest6-addition",
        f"{FIRST}-addition",
    ]


def test_does_not_read_the_archive_when_the_season_held_a_contest_before_the_release(
    tmp_path: Path,
) -> None:
    contests = [CociContest(number=1, held=RELEASED_AFTER), CociContest(number=2)]
    site = coci_site(contests)
    site = {url: page for url, page in site.items() if "archive" not in url}
    assert outcomes(_collect(tmp_path, contests, site)) == [
        ("coci-2026_2027-contest2-addition", "easy")
    ]


def test_excludes_a_contest_that_publishes_no_tasks_yet(tmp_path: Path) -> None:
    assert outcomes(_collect(tmp_path, [CociContest(published=False)])) == [
        (FIRST, "publishes no tasks or no test data yet")
    ]


def test_excludes_a_contest_whose_files_cannot_be_fetched(tmp_path: Path) -> None:
    site = coci_site([CociContest()])
    del site["https://hsin.hr/coci/contest1_tasks.pdf"]
    [(problem_id, reason)] = outcomes(_collect(tmp_path, [CociContest()], site))
    assert problem_id == FIRST
    assert reason.startswith("contest not fetched: cannot download")


def test_excludes_tasks_the_set_does_not_take(tmp_path: Path) -> None:
    tasks = (
        CociTask(name="Game", prose="This is an interactive task."),
        CociTask(name="Missing", tests=False),
    )
    assert outcomes(_collect(tmp_path, [CociContest(tasks=tasks)])) == [
        (f"{FIRST}-game", "interactive problem"),
        (f"{FIRST}-missing", "no test data for the problem"),
    ]


def test_a_task_that_accepts_any_answer_needs_a_checker(tmp_path: Path) -> None:
    task = CociTask(prose="If there are several solutions, output any of them.")
    [read] = _collect(tmp_path, [CociContest(tasks=(task,))])
    assert isinstance(read, tuple)
    assert read[0].needs_checker


def test_a_task_without_a_python_solution_has_no_reference(tmp_path: Path) -> None:
    [read] = _collect(tmp_path, [CociContest(tasks=(CociTask(solution=False),))])
    assert isinstance(read, tuple)
    assert read[0].references == ()


def test_reads_the_time_limit_and_figures(tmp_path: Path) -> None:
    task = CociTask(time="2.5 seconds", figure=True)
    [read] = _collect(tmp_path, [CociContest(tasks=(task,))])
    assert isinstance(read, tuple)
    assert (read[0].source_time_seconds, read[0].figure) == (2.5, True)


def test_the_source_is_named_coci() -> None:
    assert CociSource().name == "coci"
